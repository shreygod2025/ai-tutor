/**
 * Erasing a learner's data against a real Postgres and the real storage adapter: what goes,
 * what stays, and who may ask.
 *
 * Opt-in (`DB_INTEGRATION=1` with `DATABASE_URL` pointing at a migrated database),
 * because it writes rows.
 *
 * Env (the repo `.env` is not read under test): `DB_INTEGRATION`, `DATABASE_URL`. Storage
 * is the `fs` driver at `UPLOAD_FS_ROOT` (default `apps/web/.uploads`) unless `STORAGE_DRIVER`
 * says otherwise. The worker bearer needs nothing: it is read as the sweep route reads it.
 */
import { randomUUID } from "node:crypto";

import { describe, expect, it } from "vitest";

import { LIMITS } from "@tutor/contracts";

import { POST as sweepRoute } from "@/app/api/internal/retention/sweep/route";
import { query as sql } from "@/lib/db/client";
import { finalizeSessionRecord, insertSessionRecord } from "@/lib/db/sessions";
import { eraseSession, eraseStudent, sweepExpired } from "@/lib/privacy/erase";
import { buildAssetKey, mintAssetId } from "@/lib/storage/assetKey";
import { getStorage } from "@/lib/storage/storage";

import { workerSecret } from "./support/worker";

const PRIVACY = LIMITS.privacy;
const PNG = Uint8Array.from([0x89, 0x50, 0x4e, 0x47, 1, 2, 3]);

/** A finished session of `student`, with a summary, a launch context, a checkpoint and an upload. */
async function finished(tenantId: string, student: string) {
  const sessionId = randomUUID();
  await insertSessionRecord({
    sessionId,
    tenantId,
    userId: student,
    mode: LIMITS.enums.mode[0],
    lessonPlanId: "pte-read-aloud",
    locale: LIMITS.enums.locale[0],
  });
  await sql(
    "INSERT INTO session_context(session_id,tenant_id,launch_id,launch_sha256,handoff) VALUES($1,$2,$3,$4,$5)",
    [sessionId, tenantId, randomUUID(), "a".repeat(64), JSON.stringify({ student: { id: student, name: "Asha" } })],
  );
  await sql(
    "INSERT INTO session_checkpoints(session_id,tenant_id,checkpoint) VALUES($1,$2,$3)",
    [sessionId, tenantId, JSON.stringify({ memory: "They said: I am nervous about speaking" })],
  );
  await sql("INSERT INTO session_dispatches(session_id,tenant_id) VALUES($1,$2)", [sessionId, tenantId]);
  await sql("INSERT INTO session_lessons(session_id,tenant_id,lesson_id,version) VALUES($1,$2,$3,$4)", [
    sessionId, tenantId, "pte-read-aloud", "b".repeat(64),
  ]);
  const upload = buildAssetKey({ tenantId, sessionId, assetId: mintAssetId() });
  await getStorage().put(upload, PNG, "image/png");
  expect(
    await finalizeSessionRecord({
      sessionId,
      tenantId,
      endReason: "completed",
      durationSeconds: 600,
      summary: 'They answered: "I am nervous about speaking"',
      latency: { turns: 12, voiceLoopP50Ms: 800, voiceLoopP95Ms: 1100 },
      breakdown: [
        { meter: "llm", provider: "deepseek", model: "deepseek-flash", units: 5200, unitType: "tokens", meteredUsd: 0.0012, pricingStatus: LIMITS.enums.pricingStatus[0] },
      ],
    }),
  ).toBe(true);
  return { sessionId, upload };
}

const one = async <Row extends Record<string, unknown>>(text: string, params: unknown[]) =>
  ((await sql<Row>(text, params)) ?? [])[0];
const sweep = (secret: string) =>
  sweepRoute(
    new Request("https://tutor.test/api/internal/retention/sweep", {
      method: "POST",
      headers: { Authorization: `Bearer ${secret}` },
    }),
  );
const count = async (table: string, sessionId: string) =>
  Number((await one<{ n: string }>(`SELECT COUNT(*) AS n FROM ${table} WHERE session_id=$1`, [sessionId])).n);

describe.skipIf(process.env.DB_INTEGRATION !== "1")("erasing learner data", () => {
  it("removes who the learner was and what they did, and keeps what the session cost", async () => {
    const tenantId = `it-${randomUUID()}`;
    const { sessionId, upload } = await finished(tenantId, "stu-7");

    expect(await eraseSession(tenantId, sessionId)).toBe("erased");

    const session = await one<Record<string, unknown>>(
      "SELECT user_id,summary,erased_at,duration_seconds,metered_usd::float8 AS metered_usd,latency FROM sessions WHERE id=$1",
      [sessionId],
    );
    expect(session).toMatchObject({
      user_id: PRIVACY.erasedStudentId,
      summary: null,
      duration_seconds: 600,
      metered_usd: 0.0012,
      latency: { turns: 12, voiceLoopP50Ms: 800, voiceLoopP95Ms: 1100 },
    });
    expect(session.erased_at).toBeTruthy();
    for (const table of ["session_context", "session_checkpoints", "session_dispatches", "session_lessons"])
      expect(await count(table, sessionId)).toBe(0);
    expect(await count("session_cost_breakdown", sessionId)).toBe(1);
    expect(await getStorage().get(upload)).toBeNull();
    // Asking again changes nothing.
    expect(await eraseSession(tenantId, sessionId)).toBe("erased");
  });

  it("is scoped to the tenant, and leaves a lesson that is still running", async () => {
    const tenantId = `it-${randomUUID()}`;
    const { sessionId, upload } = await finished(tenantId, "stu-8");
    expect(await eraseSession("another-tenant", sessionId)).toBe("unknown");
    expect(await getStorage().get(upload)).not.toBeNull();

    const running = randomUUID();
    await insertSessionRecord({
      sessionId: running, tenantId, userId: "stu-8",
      mode: LIMITS.enums.mode[0], lessonPlanId: "pte-read-aloud", locale: LIMITS.enums.locale[0],
    });
    expect(await eraseSession(tenantId, running)).toBe("in_progress");
    expect(await eraseStudent(tenantId, "stu-8")).toEqual({ erased: 1, inProgress: 1 });
    expect(await eraseStudent(tenantId, "stu-8")).toEqual({ erased: 0, inProgress: 1 });
  });

  it("sweeps sessions past the retention period, and only for the worker's secret", async () => {
    const tenantId = `it-${randomUUID()}`;
    const old = await finished(tenantId, "stu-9");
    const recent = await finished(tenantId, "stu-9");
    await sql("UPDATE sessions SET started_at=clock_timestamp() - ($2 * interval '1 day') WHERE id=$1", [
      old.sessionId, PRIVACY.retentionDays + 1,
    ]);
    expect((await sweep("not-the-secret")).status).toBe(401);
    const response = await sweep(workerSecret());
    expect(response.status).toBe(200);
    expect((await response.json()).erased).toBeGreaterThanOrEqual(1);
    const erasedAt = async (id: string) =>
      (await one<{ erased_at: Date | null }>("SELECT erased_at FROM sessions WHERE id=$1", [id])).erased_at;
    expect(await erasedAt(old.sessionId)).toBeTruthy();
    expect(await erasedAt(recent.sessionId)).toBeNull();
  });

  it("erases a learner's record with their data, and sweeps a record not written for the retention period", async () => {
    const tenantId = `it-${randomUUID()}`;
    const write = (student: string, daysAgo: number) =>
      sql(
        `INSERT INTO learner_profile(tenant_id,student_id,targets,updated_at)
         VALUES($1,$2,$3,clock_timestamp() - ($4 * interval '1 day'))`,
        [tenantId, student, JSON.stringify({ "pte-read-aloud": { policyVersion: "v", targets: [] } }), daysAgo],
      );
    await write("stu-10", 0);
    await write("stu-11", PRIVACY.retentionDays + 1);
    await write("stu-12", 0);
    await finished(tenantId, "stu-10");
    expect(await eraseStudent(tenantId, "stu-10")).toEqual({ erased: 1, inProgress: 0 });
    // Another tenant's learner of the same id keeps theirs.
    const other = `it-${randomUUID()}`;
    await sql("INSERT INTO learner_profile(tenant_id,student_id) VALUES($1,$2)", [other, "stu-10"]);
    while ((await sweepExpired()).remaining);
    const left = (await sql<{ tenant_id: string; student_id: string }>(
      "SELECT tenant_id,student_id FROM learner_profile WHERE tenant_id IN ($1,$2)",
      [tenantId, other],
    ))!;
    expect(left.map((row) => [row.tenant_id === tenantId ? "this" : "other", row.student_id]).sort()).toEqual([
      ["other", "stu-10"],
      ["this", "stu-12"],
    ]);
  });

  it("deletes checkpoint receipts past the idempotency window and keeps the session's recent ones", async () => {
    const tenantId = `it-${randomUUID()}`;
    const { sessionId } = await finished(tenantId, "stu-10");
    const receipt = async (ageSeconds: number) => {
      const operationId = randomUUID();
      await sql(
        `INSERT INTO session_checkpoint_operations(session_id,operation_id,request_sha256,response_json,created_at)
         VALUES($1,$2,$3,'{}'::jsonb,clock_timestamp() - ($4 * interval '1 second'))`,
        [sessionId, operationId, "c".repeat(64), ageSeconds],
      );
      return operationId;
    };
    const window = LIMITS.materials.checkpoint.idempotencyRetentionSeconds;
    await receipt(window + 60);
    const recent = await receipt(0);

    const response = await sweep(workerSecret());
    expect(response.status).toBe(200);
    expect((await response.json()).receipts).toBeGreaterThanOrEqual(1);
    const left = await sql<{ operation_id: string }>(
      "SELECT operation_id FROM session_checkpoint_operations WHERE session_id=$1",
      [sessionId],
    );
    expect(left?.map((row) => row.operation_id)).toEqual([recent]);
    // The session itself is inside its retention: nothing else of it was touched.
    expect(await count("session_checkpoints", sessionId)).toBe(1);
  });
});
