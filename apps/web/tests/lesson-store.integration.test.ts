/**
 * The central lesson store against a real Postgres: register, lease, prepare, plan, pin,
 * re-plan in the shadow of the plan taught, withdraw and approve.
 *
 * Opt-in (`DB_INTEGRATION=1` with `DATABASE_URL` pointing at a migrated database),
 * because it writes rows. It drives the same route handlers the tutor worker calls.
 *
 * Env (the repo `.env` is not read under test): `DB_INTEGRATION`, `DATABASE_URL`. Storage
 * is the `fs` driver at `UPLOAD_FS_ROOT` (default `apps/web/.uploads`) unless `STORAGE_DRIVER`
 * says otherwise. The worker bearer needs nothing: it is read as the routes read it.
 */
import { randomUUID } from "node:crypto";

import { describe, expect, it, vi } from "vitest";

import { LIMITS } from "@tutor/contracts";

import { GET as assetRoute } from "@/app/api/internal/lessons/asset/route";
import { POST as claimRoute } from "@/app/api/internal/lessons/claim/route";
import { POST as completeRoute } from "@/app/api/internal/lessons/complete/route";
import { query as sql } from "@/lib/db/client";
import { registerLesson } from "@/lib/lessons/registerLesson";
import { ensureCurrentPlan } from "@/lib/lessons/replan";
import {
  approveDocument,
  bindSessionLesson,
  currentPlan,
  findLesson,
  latestLesson,
  lessonAssetStorageKey,
  lessonPdfStorageKey,
  preparingLesson,
  sessionLesson,
  sessionLessonAssetKey,
  takeStalledPrepare,
  withdrawTopic,
} from "@/lib/lessons/repository";
import { getStorage } from "@/lib/storage/storage";

import { pdf } from "./support/pdf";
import { workerSecret } from "./support/worker";

// A prepare job is a LiveKit dispatch; here the test plays the worker.
vi.mock("@/lib/lessons/dispatchPrepare", () => ({ dispatchPrepare: async () => true }));

const HOST = LIMITS.session.htmlIngestion.allowedHosts[0];
const AUDIO = `https://${HOST}/ai-tutor/clip.mp3`;
const MP3 = Uint8Array.from([0x49, 0x44, 0x33, 0x04, 0, 0, 0, 0, 0, 0, 1, 2, 3, 4]);

function lessonPdf(salt: string): Promise<Uint8Array> {
  return pdf([{ lines: [
    { text: "Play Audio 1", x: 450, y: 610, link: AUDIO },
    { text: "Repeat Sentence Basics", x: 50, y: 700 },
    { text: `You hear one sentence once and repeat it. ${salt}`, x: 50, y: 680 },
    { text: "Example 1", x: 50, y: 610 },
  ] }]);
}

const worker = () => ({
  Authorization: `Bearer ${workerSecret()}`,
  "Content-Type": "application/json",
});

function post(handler: (request: Request) => Promise<Response>, body: unknown) {
  return handler(
    new Request("https://tutor.test/internal", {
      method: "POST",
      headers: worker(),
      body: JSON.stringify(body),
    }),
  );
}

function world() {
  return {
    storage: getStorage(),
    fetchImpl: (async () => new Response(Buffer.from(MP3))) as typeof fetch,
    resolveHost: async () => ["93.184.216.34"],
  };
}

/** Reading three PDFs is the slow part: the first run after a cold start takes longer than vitest's default. */
const PDF_TEST_MS = 20_000;

describe.skipIf(process.env.DB_INTEGRATION !== "1")("central lesson store", () => {
  it("registers once, leases to one worker, stores the plan and pins a session to it", async () => {
    const tenantId = `it-${randomUUID()}`;
    const lessonId = "pte-repeat-sentence";
    const bytes = await lessonPdf(randomUUID());
    const deps = world();

    const { lesson, document } = await registerLesson(
      { tenantId, categoryId: "100140", categoryName: "pte", lessonId, bytes },
      deps,
    );
    expect(lesson.status).toBe("preparing");
    // The bytes are kept and the reading is an approved document with its report.
    expect(await deps.storage.get(lessonPdfStorageKey(tenantId, lesson.version))).not.toBeNull();
    expect(document?.state).toBe("approved");
    expect(document?.report.recordings.linked).toBe(1);
    const again = await registerLesson({ tenantId, categoryId: "100140", categoryName: "pte", lessonId, bytes }, deps);
    expect(again.lesson.version).toBe(lesson.version);
    expect(again.document?.id).toBe(document?.id);
    const media = lesson.sources[0].media![0];
    const ref = { tenantId, lessonId, version: lesson.version };

    // Just registered: its prepare job is on its way. Left alone past a lease, it is stalled,
    // and that is reported once per lease period.
    expect(await takeStalledPrepare(tenantId, lessonId, lesson.version)).toBe(false);
    await sql("UPDATE lessons SET updated_at=now()-interval '1 hour' WHERE tenant_id=$1", [tenantId]);
    expect(await takeStalledPrepare(tenantId, lessonId, lesson.version)).toBe(true);
    expect(await takeStalledPrepare(tenantId, lessonId, lesson.version)).toBe(false);

    // A launch before the first plan is ready is taught the version its session prepares.
    expect(await currentPlan(tenantId, lessonId)).toBeNull();
    expect((await preparingLesson(tenantId, lessonId))?.version).toBe(lesson.version);

    // Two workers ask: exactly one is handed the lease, with the reading's blocks.
    const first = await (await post(claimRoute, { ...ref, owner: "worker-a" })).json();
    const second = await (await post(claimRoute, { ...ref, owner: "worker-b" })).json();
    expect([first.state, second.state]).toEqual(["claimed", "held"]);
    expect(first.lesson.ir.irVersion).toBe(LIMITS.lesson.document.irVersion);
    expect(first.lesson.sources[0].media[0].assetId).toBe(media.assetId);
    await sql("UPDATE lessons SET updated_at=now()-interval '1 hour' WHERE tenant_id=$1", [tenantId]);
    expect(await takeStalledPrepare(tenantId, lessonId, lesson.version)).toBe(false);

    // The lease holder can read the lesson's file; nobody can read another tenant's.
    const query = new URLSearchParams({ ...ref, assetId: media.assetId });
    const file = await assetRoute(new Request(`https://tutor.test/asset?${query}`, { headers: worker() }));
    expect(file.status).toBe(200);
    expect(new Uint8Array(await file.arrayBuffer())).toEqual(MP3);
    const foreign = new URLSearchParams({ ...ref, tenantId: "someone-else", assetId: media.assetId });
    expect(
      (await assetRoute(new Request(`https://tutor.test/asset?${foreign}`, { headers: worker() }))).status,
    ).toBe(404);

    // Only the lease holder's result is stored, as a plan, and the topic moves to it.
    const result = {
      ...ref,
      status: "ready",
      blueprint: {
        schemaVersion: LIMITS.lesson.blueprintSchemaVersion,
        title: "Repeat Sentence",
        compilerVersion: "an-older-compiler",
      },
      sources: [{ ...lesson.sources[0], media: [{ ...media, about: "One sentence." }] }],
    };
    expect((await post(completeRoute, { ...result, owner: "worker-b" })).status).toBe(409);
    expect((await post(completeRoute, { ...result, owner: "worker-a" })).status).toBe(200);
    const live = await currentPlan(tenantId, lessonId);
    expect(live?.plan.blueprint).toEqual(result.blueprint);
    expect(live?.plan.sources[0].media![0].about).toBe("One sentence.");
    await expect(sql("UPDATE lesson_plans SET title='changed' WHERE id=$1", [live!.plan.id])).rejects.toThrow();

    // A session pinned to the plan is taught it, and may read its files.
    const sessionId = randomUUID();
    expect(await sessionLessonAssetKey(sessionId, tenantId, media.assetId)).toBeNull();
    await bindSessionLesson(sessionId, tenantId, lessonId, lesson.version, live!.plan.id);
    const taught = await (await post(claimRoute, { ...ref, owner: sessionId })).json();
    expect(taught.state).toBe("ready");
    expect(taught.lesson.blueprint.title).toBe("Repeat Sentence");
    expect(await sessionLessonAssetKey(sessionId, tenantId, media.assetId)).toBe(
      lessonAssetStorageKey(tenantId, lesson.version, media.assetId),
    );
    expect((await sessionLesson(sessionId, tenantId))?.blueprint).toEqual(result.blueprint);

    // The compiler has moved since that plan was asked for: it is planned again in the shadow
    // of the one taught. Learners keep the current plan until the new one is ready, then move.
    await sql("UPDATE lessons SET target_compiler_version='an-older-compiler' WHERE tenant_id=$1", [tenantId]);
    expect(await ensureCurrentPlan(tenantId, lessonId, () => deps)).toBe(true);
    expect(await ensureCurrentPlan(tenantId, lessonId, () => deps)).toBe(false);
    expect((await findLesson(tenantId, lessonId, lesson.version))?.blueprint).toEqual(result.blueprint);
    expect((await currentPlan(tenantId, lessonId))?.plan.id).toBe(live!.plan.id);
    const fresh = randomUUID();
    await bindSessionLesson(fresh, tenantId, lessonId, lesson.version);
    // A session with no pin is taught the newest plan at once: no learner waits on a re-plan.
    expect((await (await post(claimRoute, { ...ref, owner: fresh })).json()).lesson.blueprint).toEqual(result.blueprint);
    expect((await (await post(claimRoute, { ...ref, owner: "job" })).json()).state).toBe("claimed");
    const replanned = { ...result, blueprint: { ...result.blueprint, compilerVersion: LIMITS.lesson.compilerVersion } };
    expect((await post(completeRoute, { ...replanned, owner: "job" })).status).toBe(200);
    const moved = await currentPlan(tenantId, lessonId);
    expect(moved?.plan.compiler_version).toBe(LIMITS.lesson.compilerVersion);
    expect((await sessionLesson(sessionId, tenantId))?.blueprint).toEqual(result.blueprint);
    expect(await ensureCurrentPlan(tenantId, lessonId, () => deps)).toBe(false);

    // A changed PDF is a new version; learners keep the current plan while it prepares ...
    const changed = await registerLesson(
      { tenantId, categoryId: "100140", categoryName: "pte", lessonId, bytes: await lessonPdf(randomUUID()) },
      deps,
    );
    expect(changed.lesson.version).not.toBe(lesson.version);
    expect((await latestLesson(tenantId, lessonId))?.version).toBe(changed.lesson.version);
    expect((await currentPlan(tenantId, lessonId))?.plan.id).toBe(moved!.plan.id);
    // ... and when it fails to prepare, the working plan stays the lesson.
    const next = { tenantId, lessonId, version: changed.lesson.version };
    await post(claimRoute, { ...next, owner: "worker-a" });
    expect((await post(completeRoute, { ...next, owner: "worker-a", status: "failed", error: "no text" })).status).toBe(200);
    expect((await currentPlan(tenantId, lessonId))?.plan.id).toBe(moved!.plan.id);

    // Publishing the first PDF again makes it the newest without preparing it twice ...
    const back = await registerLesson({ tenantId, categoryId: "100140", categoryName: "pte", lessonId, bytes }, deps);
    expect(back.lesson.status).toBe("ready");
    expect(back.lesson.extractor_version).toBe(LIMITS.lesson.extractorVersion);
    // ... unless the reader has changed since: the kept bytes are read again in the shadow
    // of the plan taught, which stays live when the re-read fails to prepare.
    await sql("UPDATE lessons SET extractor_version='' WHERE tenant_id=$1 AND version=$2", [tenantId, lesson.version]);
    expect(await ensureCurrentPlan(tenantId, lessonId, () => deps)).toBe(true);
    const reread = await findLesson(tenantId, lessonId, lesson.version);
    expect(reread?.status).toBe("preparing");
    expect(reread?.extractor_version).toBe(LIMITS.lesson.extractorVersion);
    expect(reread?.blueprint).toEqual(replanned.blueprint);
    expect(reread?.sources[0].media![0].assetId).not.toBe(media.assetId);
    await post(claimRoute, { ...ref, owner: "job" });
    expect((await post(completeRoute, { ...ref, owner: "job", status: "failed", error: "compile failed" })).status).toBe(200);
    expect((await currentPlan(tenantId, lessonId))?.plan.id).toBe(moved!.plan.id);
    // A failed re-plan is not retried on every launch; publishing again retries it.
    expect(await ensureCurrentPlan(tenantId, lessonId, () => deps)).toBe(false);

    // Withdrawn, the topic is taught to nobody new; the pinned session keeps its plan.
    expect(await withdrawTopic(tenantId, lessonId)).toBe(true);
    expect(await currentPlan(tenantId, lessonId)).toBeNull();
    expect(await preparingLesson(tenantId, lessonId)).toBeNull();
    expect((await sessionLesson(sessionId, tenantId))?.blueprint).toEqual(result.blueprint);
    // Approved again, its newest plan of the newest version is current again.
    const approved = await approveDocument(tenantId, lessonId, lesson.version);
    expect(approved?.document.state).toBe("approved");
    expect((await currentPlan(tenantId, lessonId))?.plan.id).toBe(moved!.plan.id);
  }, PDF_TEST_MS);
});
