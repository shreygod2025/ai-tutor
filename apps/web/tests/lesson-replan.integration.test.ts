/**
 * Plans of a shape the worker no longer teaches, and re-plans that fail, against a real
 * Postgres: what production holds after migration 0015 (every plan the release before made,
 * `topic_current` pointing at them), and what a launch, a worker's claim, the publisher's
 * status and a bench upload do with it.
 *
 * Opt-in (`DB_INTEGRATION=1` with `DATABASE_URL` pointing at a migrated database). Storage
 * is the `fs` driver at `UPLOAD_FS_ROOT` unless `STORAGE_DRIVER` says otherwise.
 */
import { createHash, randomUUID } from "node:crypto";

import { describe, expect, it, vi } from "vitest";

import { LIMITS } from "@tutor/contracts";

import { POST as claimRoute } from "@/app/api/internal/lessons/claim/route";
import { POST as completeRoute } from "@/app/api/internal/lessons/complete/route";
import { GET as outdatedRoute, POST as replanRoute } from "@/app/api/internal/lessons/replan/route";
import { GET as statusRoute } from "@/app/api/lessons/[topicId]/route";
import { query as sql } from "@/lib/db/client";
import { insertSessionRecord } from "@/lib/db/sessions";
import { notesPdfForSession } from "@/lib/notes/notesForSession";
import { UPLOAD_CATEGORY, UPLOAD_TENANT_ID, uploadedLessonId } from "@/lib/dev/uploadedLesson";
import { extractPdfLesson } from "@/lib/lessonPlan/extractPdfLesson";
import { LessonNotAvailableError, openLesson } from "@/lib/lessons/openLesson";
import { registerLesson } from "@/lib/lessons/registerLesson";
import { ensureCurrentPlan } from "@/lib/lessons/replan";
import {
  bindSessionLesson,
  currentPlan,
  findLesson,
  insertLesson,
  OUTDATED_PLAN_ERROR,
  outdatedTopics,
  preparingLesson,
  sessionLesson,
  topicPlan,
  withdrawTopic,
} from "@/lib/lessons/repository";
import { getStorage } from "@/lib/storage/storage";

import { pdf } from "./support/pdf";
import { THOUGHT_GROUPS } from "./support/thoughtGroups";
import { workerSecret } from "./support/worker";

const dispatched = vi.hoisted(() => [] as string[]);
vi.mock("@/lib/lessons/dispatchPrepare", () => ({
  dispatchPrepare: async (job: { lessonId: string }) => {
    dispatched.push(job.lessonId);
    return true;
  },
}));

const SCHEMA = LIMITS.lesson.blueprintSchemaVersion;
const PREPARE = LIMITS.lesson.prepare;
const [PREPARING, READY, FAILED] = LIMITS.enums.lessonStatus;
const V1 = { title: "Repeat Sentence", segments: [{ id: "s1" }], compilerVersion: "2026-10-30.1" };
const v2 = (title: string, compilerVersion: string = LIMITS.lesson.compilerVersion) => ({
  schemaVersion: SCHEMA,
  compilerVersion,
  title,
});

/** One tenant per case, each with its own publishing key, configured before any route reads it. */
const TENANTS = {
  shape: `shape-${randomUUID()}`,
  retry: `retry-${randomUUID()}`,
  stuck: `stuck-${randomUUID()}`,
  between: `between-${randomUUID()}`,
};
const publisherKey = (tenantId: string) => `publisher-${tenantId}`;
vi.stubEnv(
  "TCY_MATERIAL_CREDENTIALS",
  JSON.stringify(
    Object.values(TENANTS).map((tenantId) => ({
      id: tenantId,
      tenantId,
      tokenSha256: createHash("sha256").update(publisherKey(tenantId)).digest("hex"),
      scopes: [...LIMITS.enums.materialServiceScope],
    })),
  ),
);

const worker = () => ({ Authorization: `Bearer ${workerSecret()}`, "Content-Type": "application/json" });

async function post(handler: (request: Request) => Promise<Response>, body: unknown) {
  return handler(new Request("https://tutor.test/internal", { method: "POST", headers: worker(), body: JSON.stringify(body) }));
}

async function claim(ref: object, owner: string) {
  return (await post(claimRoute, { ...ref, owner })).json();
}

/** What the publisher's status poll answers for the topic. */
async function status(tenantId: string, topicId: string) {
  const response = await statusRoute(
    new Request(`https://tutor.test/api/lessons/${topicId}`, {
      headers: { Authorization: `Bearer ${publisherKey(tenantId)}` },
    }),
    { params: Promise.resolve({ topicId }) },
  );
  return response.json();
}

function world() {
  return {
    storage: getStorage(),
    fetchImpl: (async () => new Response("unused")) as typeof fetch,
    resolveHost: async () => ["93.184.216.34"],
  };
}

function lessonPdf(salt: string): Promise<Uint8Array> {
  return pdf([{ lines: [
    { text: "Repeat Sentence Basics", x: 50, y: 700 },
    { text: `You hear one sentence once and repeat it. ${salt}`, x: 50, y: 680 },
  ] }]);
}

/**
 * A lesson as the release before plans left it and migration 0015 seeded it: a ready
 * version read by an older reader with no document, its plan of the earlier shape, the
 * topic's current plan, and a session pinned to that plan.
 */
async function earlierLesson(tenantId: string, lessonId: string, version = randomUUID().replace(/-/g, "").padEnd(64, "0")) {
  await insertLesson({
    tenantId, lessonId, version, title: "Repeat Sentence", categoryId: "100140", categoryName: "pte",
    locale: "en", sourceUrl: null, sources: [{ id: "page-1", title: "Page 1", text: "You hear one sentence once." }],
  });
  await sql(
    `UPDATE lessons SET status='ready',blueprint=$4::jsonb,target_compiler_version='',extractor_version=''
     WHERE tenant_id=$1 AND lesson_id=$2 AND version=$3`,
    [tenantId, lessonId, version, JSON.stringify(V1)],
  );
  const planId = randomUUID();
  await sql(
    `INSERT INTO lesson_plans(id,tenant_id,topic_id,version,compiler_version,title,locale,sources,blueprint)
     SELECT $4,tenant_id,lesson_id,version,$5,title,locale,sources,blueprint FROM lessons
     WHERE tenant_id=$1 AND lesson_id=$2 AND version=$3`,
    [tenantId, lessonId, version, planId, V1.compilerVersion],
  );
  await sql("INSERT INTO topic_current(tenant_id,topic_id,plan_id) VALUES($1,$2,$3)", [tenantId, lessonId, planId]);
  const pinned = randomUUID();
  await bindSessionLesson(pinned, tenantId, lessonId, version, planId);
  return { version, planId, pinned, ref: { tenantId, lessonId, version } };
}

/** A test that reads a PDF: the first run after a cold start takes longer than vitest's default. */
const PDF_TEST_MS = 20_000;

/** A failure that happened long enough ago to be tried again. */
async function ageFailure(tenantId: string) {
  await sql(
    "UPDATE lessons SET updated_at=now()-make_interval(secs => $2) WHERE tenant_id=$1",
    [tenantId, PREPARE.replanRetrySeconds + 1],
  );
}

describe.skipIf(process.env.DB_INTEGRATION !== "1")("plans of an older shape and failed re-plans", () => {
  it("plans an older-shape topic again: a launch is not pinned to it, the claim takes the lease, and its sessions move to the new plan", async () => {
    const tenantId = TENANTS.shape;
    const lessonId = "688557";
    dispatched.length = 0;
    const { version, planId, pinned, ref } = await earlierLesson(tenantId, lessonId);

    // The topic's plan is kept, and taught to nobody new.
    expect(await currentPlan(tenantId, lessonId)).toBeNull();
    expect((await topicPlan(tenantId, lessonId))?.plan.id).toBe(planId);
    expect(await preparingLesson(tenantId, lessonId)).toBeNull();
    expect(await outdatedTopics(tenantId)).toEqual([
      { tenantId, topicId: lessonId, version, status: READY, error: null, failures: 0, degraded: false },
    ]);

    // A launch plans it again and is taught the version, pinned to no plan.
    const launch = { topicId: lessonId, topicName: "Repeat Sentence", categoryId: "100140", categoryName: "pte", language: "en" as const };
    const opened = await openLesson(tenantId, launch, world);
    expect(opened).toMatchObject({ planId: null, lesson: { version, lesson_id: lessonId } });
    expect((await findLesson(tenantId, lessonId, version))?.status).toBe(PREPARING);
    const target = await sql<{ target_compiler_version: string }>(
      "SELECT target_compiler_version FROM lessons WHERE tenant_id=$1",
      [tenantId],
    );
    expect(target?.[0].target_compiler_version).toBe(LIMITS.lesson.compilerVersion);
    expect(dispatched).toEqual([lessonId]);
    // A second launch while it is made starts nothing more.
    expect((await openLesson(tenantId, launch, world)).planId).toBeNull();
    expect(dispatched).toEqual([lessonId]);
    expect((await outdatedTopics(tenantId))[0].status).toBe(PREPARING);
    expect((await status(tenantId, lessonId)).status).toBe(PREPARING);

    // The launched session's worker is not handed the old plan: it takes the lease.
    const fresh = randomUUID();
    await bindSessionLesson(fresh, tenantId, lessonId, version, opened.planId);
    expect((await claim(ref, fresh)).state).toBe("claimed");
    // The session pinned to the old plan waits for the new one, and is never handed the old.
    expect((await claim(ref, pinned)).state).toBe("held");

    // A plan of the old shape (a worker of the earlier release, mid-deploy) is not stored,
    // and its lease is let go at once: the version stays preparing, nobody holds it, and
    // the next claimant takes it instead of waiting for the lease to run out.
    const pages = (await findLesson(tenantId, lessonId, version))!.sources;
    const earlier = { ...ref, owner: fresh, status: READY, sources: pages, blueprint: V1 };
    expect((await post(completeRoute, earlier)).status).toBe(400);
    expect(await findLesson(tenantId, lessonId, version)).toMatchObject({ status: PREPARING, lease_owner: null });
    expect((await claim(ref, pinned)).state).toBe("claimed");
    // One of the shape taught is stored, and the session that made it is pinned to it.
    const made = { ...ref, owner: pinned, status: READY, sources: pages, blueprint: THOUGHT_GROUPS };
    expect((await post(completeRoute, made)).status).toBe(200);
    const moved = await currentPlan(tenantId, lessonId);
    expect(moved?.plan.blueprint).toEqual(THOUGHT_GROUPS);
    expect((await sessionLesson(pinned, tenantId))?.blueprint).toEqual(THOUGHT_GROUPS);

    // The session whose result was refused is pinned to the new plan when it asks again;
    // the old plan stays.
    const repinned = await claim(ref, fresh);
    expect(repinned.state).toBe(READY);
    expect(repinned.lesson.blueprint).toEqual(THOUGHT_GROUPS);
    expect((await sessionLesson(fresh, tenantId))?.blueprint).toEqual(THOUGHT_GROUPS);
    expect((await sql<{ n: number }>("SELECT count(*)::int AS n FROM lesson_plans WHERE id=$1", [planId]))?.[0].n).toBe(1);

    // The learner's notes are the new plan's parts, one to each target, read from the plan
    // the session is pinned to.
    await insertSessionRecord({
      sessionId: fresh, tenantId, userId: "482913", lessonPlanId: lessonId,
      mode: LIMITS.enums.mode[0], locale: LIMITS.enums.locale[0],
    });
    const notes = await notesPdfForSession(
      { sessionId: fresh, tenantId, studentId: "482913" },
      { render: async () => new Uint8Array([1]), loadImage: async () => null },
    );
    expect(notes.document.sections.map((section) => section.title)).toEqual([
      "Not a race",
      "Thought groups",
      "Pauses at punctuation",
    ]);
    expect(notes.document.sections[0].blocks.length).toBeGreaterThan(1);

    expect(await outdatedTopics(tenantId)).toEqual([]);
    expect(await status(tenantId, lessonId)).toMatchObject({ status: READY, version });
    expect(await ensureCurrentPlan(tenantId, lessonId, world)).toBe(false);
  });

  it("keeps the topic's plan when a re-plan fails, says ready, and tries again within its bounds", async () => {
    const tenantId = TENANTS.retry;
    const lessonId = "688558";
    const bytes = await lessonPdf(randomUUID());
    const { lesson } = await registerLesson({ tenantId, lessonId, categoryId: "100140", categoryName: "pte", bytes }, world());
    const ref = { tenantId, lessonId, version: lesson.version };
    expect((await claim(ref, "job")).state).toBe("claimed");
    const first = v2("Repeat Sentence", "an-older-compiler");
    expect((await post(completeRoute, { ...ref, owner: "job", status: READY, blueprint: first })).status).toBe(200);
    const taught = (await currentPlan(tenantId, lessonId))!.plan.id;

    // The compiler has moved: the version is planned again, and that fails.
    await sql("UPDATE lessons SET target_compiler_version='an-older-compiler' WHERE tenant_id=$1", [tenantId]);
    for (let attempt = 1; attempt <= PREPARE.replanAttempts; attempt += 1) {
      expect(await ensureCurrentPlan(tenantId, lessonId, world)).toBe(true);
      expect((await status(tenantId, lessonId)).status).toBe(PREPARING);
      expect((await claim(ref, `job-${attempt}`)).state).toBe("claimed");
      const failed = { ...ref, owner: `job-${attempt}`, status: FAILED, error: "the lesson failed 1 check" };
      expect((await post(completeRoute, failed)).status).toBe(200);
      // The lesson stays as it was, and the publisher is told it is ready.
      expect((await currentPlan(tenantId, lessonId))?.plan.id).toBe(taught);
      const told = await status(tenantId, lessonId);
      expect(told.status).toBe(READY);
      expect(told.error).toBeUndefined();
      expect((await findLesson(tenantId, lessonId, lesson.version))?.failures).toBe(attempt);
      // Not again at once: only once the retry period has passed.
      expect(await ensureCurrentPlan(tenantId, lessonId, world)).toBe(false);
      await ageFailure(tenantId);
    }
    // Every attempt the limit allows has failed: nothing more starts by itself.
    expect(await ensureCurrentPlan(tenantId, lessonId, world)).toBe(false);
    expect((await findLesson(tenantId, lessonId, lesson.version))?.status).toBe(FAILED);

    // Publishing the PDF again starts the count again.
    const again = await registerLesson({ tenantId, lessonId, categoryId: "100140", categoryName: "pte", bytes }, world());
    expect(again.lesson).toMatchObject({ status: PREPARING, failures: 0 });
  }, PDF_TEST_MS);

  it("does not teach an older-shape plan that cannot be made again, and says why", async () => {
    const tenantId = TENANTS.stuck;
    const lessonId = "688559";
    const { version, pinned, ref } = await earlierLesson(tenantId, lessonId);
    await sql(
      `UPDATE lessons SET status='failed',error='the lesson failed 2 checks',target_compiler_version=$2,failures=$3
       WHERE tenant_id=$1`,
      [tenantId, LIMITS.lesson.compilerVersion, PREPARE.replanAttempts],
    );
    await ageFailure(tenantId);
    const launch = { topicId: lessonId, topicName: "Repeat Sentence", categoryId: "100140", categoryName: "pte", language: "en" as const };
    await expect(openLesson(tenantId, launch, world)).rejects.toBeInstanceOf(LessonNotAvailableError);
    expect(await status(tenantId, lessonId)).toMatchObject({ status: FAILED, error: "the lesson failed 2 checks" });
    expect(await claim(ref, pinned)).toEqual({ state: FAILED, error: "the lesson failed 2 checks" });

    // Withdrawn, a version with only older-shape plans is no lesson to prepare, and its
    // status says so in words the publisher can act on.
    await sql("UPDATE lessons SET status='ready',error=NULL WHERE tenant_id=$1", [tenantId]);
    expect(await withdrawTopic(tenantId, lessonId)).toBe(true);
    expect(await status(tenantId, lessonId)).toMatchObject({ status: FAILED, error: OUTDATED_PLAN_ERROR, version });
    await sql("UPDATE lessons SET status='preparing' WHERE tenant_id=$1", [tenantId]);
    expect(await preparingLesson(tenantId, lessonId)).toBeNull();
  });

  it("says an older-shape topic is being prepared again between attempts, and a learner waiting on it tries again at once", async () => {
    const tenantId = TENANTS.between;
    const lessonId = "688562";
    const { version, pinned, ref } = await earlierLesson(tenantId, lessonId);
    const failedNow = async (failures: number) =>
      sql(
        `UPDATE lessons SET status='failed',error='the lesson failed 1 check',target_compiler_version=$2,failures=$3,
           lease_owner=NULL,lease_expires_at=NULL,updated_at=now() WHERE tenant_id=$1`,
        [tenantId, LIMITS.lesson.compilerVersion, failures],
      );
    // Its first re-plan failed a moment ago, and attempts remain.
    await failedNow(1);
    // The publisher is told it is being prepared again, not that it failed; the poll itself
    // starts nothing before the retry period.
    expect(await status(tenantId, lessonId)).toMatchObject({ status: PREPARING, version });
    expect((await findLesson(tenantId, lessonId, version))?.status).toBe(FAILED);

    // A learner launches it: it is tried again now, and they are taught the version unpinned.
    dispatched.length = 0;
    const launch = { topicId: lessonId, topicName: "Repeat Sentence", categoryId: "100140", categoryName: "pte", language: "en" as const };
    const opened = await openLesson(tenantId, launch, world);
    expect(opened).toMatchObject({ planId: null, lesson: { version } });
    expect(await findLesson(tenantId, lessonId, version)).toMatchObject({ status: PREPARING, failures: 1 });
    expect(dispatched).toEqual([lessonId]);

    // Failed again: a session waiting on it (pinned to the old plan) tries again at once too.
    await failedNow(2);
    expect((await status(tenantId, lessonId)).status).toBe(PREPARING);
    expect((await claim(ref, pinned)).state).toBe("claimed");

    // Every attempt spent: only now is it failed, and a launch refused.
    await failedNow(PREPARE.replanAttempts);
    expect(await status(tenantId, lessonId)).toMatchObject({ status: FAILED, error: "the lesson failed 1 check" });
    await expect(openLesson(tenantId, launch, world)).rejects.toBeInstanceOf(LessonNotAvailableError);
    expect((await claim(ref, pinned)).state).toBe(FAILED);
  });

  it("lists the older-shape topics for the pre-warm, plans each again once, and dispatches a stalled one again", async () => {
    const tenantId = `prewarm-${randomUUID()}`;
    const old = await earlierLesson(tenantId, "688560");
    // A topic whose plan the worker teaches is never planned again by the pre-warm.
    const current = await earlierLesson(tenantId, "688561");
    const taught = randomUUID();
    await sql(
      `INSERT INTO lesson_plans(id,tenant_id,topic_id,version,compiler_version,title,locale,sources,blueprint)
       SELECT $3,tenant_id,topic_id,version,'an-older-compiler',title,locale,sources,$4::jsonb FROM lesson_plans
       WHERE tenant_id=$1 AND id=$2`,
      [tenantId, current.planId, taught, JSON.stringify(v2("Repeat Sentence", "an-older-compiler"))],
    );
    await sql("UPDATE topic_current SET plan_id=$2 WHERE tenant_id=$1 AND topic_id='688561'", [tenantId, taught]);

    const list = async (tenant: string | null = tenantId) => {
      const url = new URL("https://tutor.test/api/internal/lessons/replan");
      if (tenant) url.searchParams.set("tenantId", tenant);
      const response = await outdatedRoute(new Request(url, { headers: worker() }));
      return { status: response.status, body: await response.json() };
    };
    const replan = async (topicId: string) => {
      const response = await post(replanRoute, { tenantId, topicId });
      return { status: response.status, body: await response.json() };
    };

    expect((await list()).body.topics).toEqual([
      { tenantId, topicId: "688560", version: old.version, status: READY, error: null, failures: 0, degraded: false },
    ]);
    // Without the worker's secret nothing is listed or started.
    const outsider = await outdatedRoute(new Request("https://tutor.test/api/internal/lessons/replan"));
    expect(outsider.status).toBe(401);

    dispatched.length = 0;
    expect((await replan("688560")).body).toEqual({
      tenantId, topicId: "688560", version: old.version, status: PREPARING, started: true,
    });
    expect(dispatched).toEqual(["688560"]);
    // Asked again while it is made, or for a topic the worker can teach: nothing is started.
    expect((await replan("688560")).body.started).toBe(false);
    expect((await replan("688561")).body.started).toBe(false);
    expect((await replan("never-published")).status).toBe(404);
    expect(dispatched).toEqual(["688560"]);
    expect((await list()).body.topics[0].status).toBe(PREPARING);

    // A prepare job the worker turned away: the next listing dispatches it again, once.
    await sql(
      "UPDATE lessons SET updated_at=now()-make_interval(secs => $2) WHERE tenant_id=$1",
      [tenantId, PREPARE.leaseSeconds + 1],
    );
    await list();
    await list();
    expect(dispatched).toEqual(["688560", "688560"]);
  });

  it("teaches a degraded plan, and plans it again when the pre-warm asks, until a whole one is current", async () => {
    const tenantId = `degraded-${randomUUID()}`;
    const lessonId = "688563";
    const { version, ref } = await earlierLesson(tenantId, lessonId);
    // The topic's current plan is of the shape taught, but degraded: a call failed and a
    // target fell back to its own blocks.
    const degradedPlan = {
      ...THOUGHT_GROUPS,
      usage: { degraded: true, degradedBy: ["t2: its author call failed"] },
    };
    expect((await claim(ref, "job-0")).state).toBe("claimed");
    const pages = (await findLesson(tenantId, lessonId, version))!.sources;
    const done = (owner: string, blueprint: unknown) =>
      post(completeRoute, { ...ref, owner, status: READY, sources: pages, blueprint });
    expect((await done("job-0", degradedPlan)).status).toBe(200);
    const current = await currentPlan(tenantId, lessonId);
    expect(current?.plan.blueprint).toEqual(degradedPlan);
    // It is taught: a launch is pinned to it.
    const launch = { topicId: lessonId, topicName: "Repeat Sentence", categoryId: "100140", categoryName: "pte", language: "en" as const };
    expect((await openLesson(tenantId, launch, world)).planId).toBe(current!.plan.id);

    const list = async () => {
      const url = new URL("https://tutor.test/api/internal/lessons/replan");
      url.searchParams.set("tenantId", tenantId);
      return (await (await outdatedRoute(new Request(url, { headers: worker() }))).json()).topics;
    };
    const replan = async () => (await post(replanRoute, { tenantId, topicId: lessonId })).json();
    expect(await list()).toEqual([
      { tenantId, topicId: lessonId, version, status: READY, error: null, failures: 0, degraded: true },
    ]);
    // The pre-warm plans it again, although nothing moved; not twice while it is made.
    expect(await replan()).toMatchObject({ status: PREPARING, started: true });
    expect((await replan()).started).toBe(false);
    // Degraded again: it stays listed, ready, and the next run plans it again.
    expect((await claim(ref, "job-1")).state).toBe("claimed");
    expect((await done("job-1", degradedPlan)).status).toBe(200);
    expect(await list()).toMatchObject([{ status: READY, degraded: true }]);
    expect((await replan()).started).toBe(true);
    // Whole: it leaves the list.
    expect((await claim(ref, "job-2")).state).toBe("claimed");
    expect((await done("job-2", THOUGHT_GROUPS)).status).toBe(200);
    expect(await list()).toEqual([]);
    expect((await currentPlan(tenantId, lessonId))?.plan.blueprint).toEqual(THOUGHT_GROUPS);
  });

  it("lists and plans again, only when asked with compiler, a topic whose current plan another compiler made, within its bounds", async () => {
    const tenantId = `compiler-${randomUUID()}`;
    const [SHAPE, DEGRADED, COMPILER] = LIMITS.enums.replanReason;
    /** Make the topic current on a plan of the shape taught, by `compilerVersion`, as the release before left it. */
    const currentOn = async (topicId: string, compilerVersion: string, blueprint: object = v2("Repeat Sentence", compilerVersion)) => {
      const lesson = await earlierLesson(tenantId, topicId);
      const planId = randomUUID();
      await sql(
        `INSERT INTO lesson_plans(id,tenant_id,topic_id,version,compiler_version,title,locale,sources,blueprint)
         SELECT $3,tenant_id,topic_id,version,$4,title,locale,sources,$5::jsonb FROM lesson_plans
         WHERE tenant_id=$1 AND id=$2`,
        [tenantId, lesson.planId, planId, compilerVersion, JSON.stringify(blueprint)],
      );
      await sql("UPDATE topic_current SET plan_id=$3 WHERE tenant_id=$1 AND topic_id=$2", [tenantId, topicId, planId]);
      return { ...lesson, planId };
    };
    const older = await currentOn("688570", "an-older-compiler");
    const shape = await earlierLesson(tenantId, "688571");
    const degradedNow = await currentOn("688572", LIMITS.lesson.compilerVersion, {
      ...THOUGHT_GROUPS,
      usage: { degraded: true, degradedBy: ["t2: its author call failed"] },
    });
    // A topic whose plan the worker teaches whole, by the compiler in force: never listed.
    await currentOn("688573", LIMITS.lesson.compilerVersion, THOUGHT_GROUPS);
    // A topic whose re-plan for the compiler in force was made, by a worker of an earlier release.
    const remade = await currentOn("688574", "an-older-compiler");
    await sql(
      "UPDATE lessons SET target_compiler_version=$3 WHERE tenant_id=$1 AND lesson_id=$2",
      [tenantId, "688574", LIMITS.lesson.compilerVersion],
    );

    const list = async (compiler?: string) => {
      const url = new URL("https://tutor.test/api/internal/lessons/replan");
      url.searchParams.set("tenantId", tenantId);
      if (compiler !== undefined) url.searchParams.set("compiler", compiler);
      const response = await outdatedRoute(new Request(url, { headers: worker() }));
      return { status: response.status, body: await response.json() };
    };
    const replan = async (topicId: string, compiler?: boolean) =>
      (await post(replanRoute, { tenantId, topicId, ...(compiler === undefined ? {} : { compiler }) })).json();
    const row = (topicId: string, version: string, reason?: string, compilerVersion?: string) => ({
      tenantId, topicId, version, status: READY, error: null, failures: 0,
      degraded: reason === DEGRADED,
      ...(reason ? { reason, compilerVersion } : {}),
    });

    // Not asked: the listing is the shape's and the degraded plan's, exactly as it always is.
    const plain = [row("688571", shape.version), { ...row("688572", degradedNow.version), degraded: true }];
    expect((await list()).body.topics).toEqual(plain);
    expect((await list("false")).body.topics).toEqual(plain);
    expect(await outdatedTopics(tenantId)).toEqual(plain);
    // Asked: each topic another compiler made too, and every topic says why and which compiler made its plan.
    const asked = [
      row("688570", older.version, COMPILER, "an-older-compiler"),
      row("688571", shape.version, SHAPE, V1.compilerVersion),
      row("688572", degradedNow.version, DEGRADED, LIMITS.lesson.compilerVersion),
      row("688574", remade.version, COMPILER, "an-older-compiler"),
    ];
    expect((await list("true")).body.topics).toEqual(asked);
    expect(await outdatedTopics(tenantId, { compiler: true })).toEqual(asked);
    expect(await list("yes")).toEqual({ status: 400, body: { code: "malformed_request", message: "malformed request" } });

    // Not asked, the pre-warm never plans a topic again for its compiler.
    dispatched.length = 0;
    expect((await replan("688570")).started).toBe(false);
    expect((await replan("688570", false)).started).toBe(false);
    expect(dispatched).toEqual([]);
    // Asked: once, as a launch would; not twice while it is made, and never a plan of the compiler in force.
    expect(await replan("688570", true)).toEqual({
      tenantId, topicId: "688570", version: older.version, status: PREPARING, started: true,
    });
    expect((await replan("688570", true)).started).toBe(false);
    expect((await replan("688573", true)).started).toBe(false);
    expect(dispatched).toEqual(["688570"]);
    expect((await list("true")).body.topics[0]).toMatchObject({ topicId: "688570", status: PREPARING });

    // Its re-plan fails: the plan it had stays current and listed, and it is tried again
    // only once the retry period has passed.
    expect((await claim(older.ref, "job-1")).state).toBe("claimed");
    const failed = { ...older.ref, owner: "job-1", status: FAILED, error: "the lesson failed 1 check" };
    expect((await post(completeRoute, failed)).status).toBe(200);
    expect((await list("true")).body.topics[0]).toMatchObject({ topicId: "688570", status: FAILED, failures: 1 });
    expect((await currentPlan(tenantId, "688570"))?.plan.id).toBe(older.planId);
    expect((await replan("688570", true)).started).toBe(false);
    await ageFailure(tenantId);
    expect((await replan("688570", true)).started).toBe(true);
    expect(dispatched).toEqual(["688570", "688570"]);

    // Made by the compiler in force: current, and off the list.
    expect((await claim(older.ref, "job-2")).state).toBe("claimed");
    const pages = (await findLesson(tenantId, "688570", older.version))!.sources;
    const made = { ...older.ref, owner: "job-2", status: READY, sources: pages, blueprint: THOUGHT_GROUPS };
    expect((await post(completeRoute, made)).status).toBe(200);
    expect((await currentPlan(tenantId, "688570"))?.plan.compiler_version).toBe(LIMITS.lesson.compilerVersion);
    expect((await list("true")).body.topics.map((topic: { topicId: string }) => topic.topicId)).toEqual([
      "688571",
      "688572",
      "688574",
    ]);

    // A topic whose re-plan for the compiler in force is made, though another compiler
    // made it, stays listed, ready, and is not started again.
    expect((await replan("688574", true)).started).toBe(false);
    expect(dispatched).toEqual(["688570", "688570"]);
  });

  it("prepares a bench PDF uploaded again under a newer reader, instead of handing its session the old plan", async () => {
    const bytes = await lessonPdf(randomUUID());
    const { sha256 } = await extractPdfLesson(bytes);
    const lessonId = uploadedLessonId(sha256);
    const { ref } = await earlierLesson(UPLOAD_TENANT_ID, lessonId, sha256);
    const { lesson } = await registerLesson(
      { tenantId: UPLOAD_TENANT_ID, lessonId, categoryId: UPLOAD_CATEGORY, categoryName: UPLOAD_CATEGORY, bytes },
      world(),
    );
    expect(lesson).toMatchObject({ status: PREPARING, extractor_version: LIMITS.lesson.extractorVersion });
    const session = randomUUID();
    await bindSessionLesson(session, UPLOAD_TENANT_ID, lessonId, sha256);
    const claimed = await claim(ref, session);
    expect(claimed.state).toBe("claimed");
    expect(claimed.lesson.ir).not.toBeNull();
  }, PDF_TEST_MS);
});
