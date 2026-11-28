/**
 * The session record against a real Postgres: what the worker posts at the end of a
 * lesson is what an administrator reads afterwards.
 *
 * Opt-in (`DB_INTEGRATION=1` with `DATABASE_URL` pointing at a migrated database),
 * because it writes rows. It drives the route the tutor worker calls.
 *
 * Env (the repo `.env` is not read under test): `DB_INTEGRATION`, `DATABASE_URL`. The
 * worker bearer needs nothing: it is read as the route reads it.
 */
import { randomUUID } from "node:crypto";

import { afterEach, describe, expect, it } from "vitest";

import { AgentDispatchHandoffSchema, LIMITS } from "@tutor/contracts";

import { GET as contextRoute } from "@/app/api/session/[sessionId]/context/route";
import { POST as endRoute } from "@/app/api/session/[sessionId]/end/route";
import { query } from "@/lib/db/client";
import { saveSessionContext } from "@/lib/db/sessionContext";
import { insertSessionRecord } from "@/lib/db/sessions";

import launchFixture from "./fixtures/tcy-demo-handoff.json";
import { workerSecret } from "./support/worker";

const [PRICED, UNPRICED] = LIMITS.enums.pricingStatus;

function end(sessionId: string, body: Record<string, unknown>, secret?: string) {
  return endRoute(
    new Request(`https://tutor.test/api/session/${sessionId}/end`, {
      method: "POST",
      headers: {
        Authorization: `Bearer ${secret ?? workerSecret()}`,
        "Content-Type": "application/json",
      },
      body: JSON.stringify(body),
    }),
    { params: Promise.resolve({ sessionId }) },
  );
}

async function started(tenantId: string): Promise<string> {
  const sessionId = randomUUID();
  expect(
    await insertSessionRecord({
      sessionId,
      tenantId,
      userId: "stu-9",
      mode: LIMITS.enums.mode[0],
      lessonPlanId: "pte-repeat-sentence",
      locale: LIMITS.enums.locale[0],
    }),
  ).toBe(true);
  return sessionId;
}

const llm = { meter: "llm", provider: "deepseek", model: "deepseek-flash", units: 5200, unitType: "tokens", meteredUsd: 0.001234, inputTokens: 5000, cachedInputTokens: 3900, outputTokens: 200, pricingStatus: PRICED };
const stt = { meter: "stt", provider: "sarvam", model: "saaras", units: 312, unitType: "seconds", meteredUsd: 0.026, pricingStatus: PRICED };

describe.skipIf(process.env.DB_INTEGRATION !== "1")("session record", () => {
  it("keeps the final cursor, the summary and cost rows that sum to the session's cost", async () => {
    const tenantId = `it-${randomUUID()}`;
    const sessionId = await started(tenantId);
    const record = {
      sessionId,
      tenantId,
      endReason: "completed",
      durationSeconds: 905,
      cursorUnitId: "pte-repeat-sentence-s4",
      cursorStepId: "s4-check",
      cursorCheckpoint: LIMITS.enums.checkpoint[3],
      unitsCompleted: 4,
      capUsd: LIMITS.cost.maxUsdPerSession,
      capHit: false,
      breakdown: [llm, stt],
      summary: 'Asked: "What are the three traits?" They answered: "content fluency" (partial).',
      latency: { turns: 31, voiceLoopP50Ms: 870, voiceLoopP95Ms: 1140, llmFirstTokenP95Ms: 620 },
    };
    expect((await end(sessionId, record)).status).toBe(204);
    // A retried end call replaces the rows; it never doubles the cost.
    expect((await end(sessionId, record)).status).toBe(204);

    const [session] = (await query<Record<string, unknown>>(
      "SELECT end_reason,duration_seconds,cursor_unit_id,cursor_step_id,cursor_checkpoint,units_completed,metered_usd::float8 AS metered_usd,pricing_status,summary,latency,ended_at FROM sessions WHERE id=$1",
      [sessionId],
    ))!;
    expect(session).toMatchObject({
      latency: record.latency,
      end_reason: "completed",
      duration_seconds: 905,
      cursor_unit_id: "pte-repeat-sentence-s4",
      cursor_step_id: "s4-check",
      cursor_checkpoint: LIMITS.enums.checkpoint[3],
      units_completed: 4,
      pricing_status: PRICED,
      summary: record.summary,
    });
    expect(session.ended_at).toBeTruthy();
    const rows = (await query<{ meter: string; metered_usd: number; cached_input_tokens: number | null }>(
      "SELECT meter,metered_usd::float8 AS metered_usd,cached_input_tokens::int AS cached_input_tokens FROM session_cost_breakdown WHERE session_id=$1 ORDER BY meter",
      [sessionId],
    ))!;
    expect(rows.map((row) => row.meter)).toEqual(["llm", "stt"]);
    expect(rows[0].cached_input_tokens).toBe(3900);
    const sum = rows.reduce((total, row) => total + row.metered_usd, 0);
    expect(session.metered_usd as number).toBeCloseTo(sum, 6);
    expect(session.metered_usd as number).toBeCloseTo(0.027234, 6);
  });

  it("records a session with an unpriced meter as unpriced, never as a smaller total", async () => {
    const tenantId = `it-${randomUUID()}`;
    const sessionId = await started(tenantId);
    const tts = { meter: "tts", provider: "rumik", model: "mulberry", units: 4100, unitType: "chars", meteredUsd: null, pricingStatus: UNPRICED };
    const record = {
      sessionId, tenantId, endReason: "student", durationSeconds: 60,
      cursorUnitId: "u1", cursorStepId: "s1-teach", cursorCheckpoint: LIMITS.enums.checkpoint[0],
      unitsCompleted: 0, capUsd: null, capHit: false, breakdown: [llm, tts],
    };
    expect((await end(sessionId, record)).status).toBe(204);
    const [session] = (await query<{ metered_usd: number | null; pricing_status: string }>(
      "SELECT metered_usd::float8 AS metered_usd,pricing_status FROM sessions WHERE id=$1",
      [sessionId],
    ))!;
    expect(session).toEqual({ metered_usd: null, pricing_status: UNPRICED });
  });

  it("keeps the model's and the voice's first times when no voice loop was measured", async () => {
    // Live, 3 Nov 2026: a learner who typed every turn has no voice loop (LiveKit measures it
    // only for a reply to spoken words); the session's latency was then never recorded.
    const tenantId = `it-${randomUUID()}`;
    const sessionId = await started(tenantId);
    const latency = { llmFirstTokenP95Ms: 1480, speechFirstByteP95Ms: 470 };
    const record = {
      sessionId, tenantId, endReason: "completed", durationSeconds: 600,
      cursorUnitId: "u1", cursorStepId: "s1-teach", cursorCheckpoint: LIMITS.enums.checkpoint[0],
      unitsCompleted: 1, capUsd: null, capHit: false, breakdown: [llm, stt], latency,
    };
    expect((await end(sessionId, record)).status).toBe(204);
    const [session] = (await query<{ latency: unknown }>("SELECT latency FROM sessions WHERE id=$1", [sessionId]))!;
    expect(session.latency).toEqual(latency);
    // A voice loop is all three of its numbers, and a latency carries at least one time.
    expect((await end(sessionId, { ...record, latency: { ...latency, turns: 3 } })).status).toBe(400);
    expect((await end(sessionId, { ...record, latency: {} })).status).toBe(400);
  });

  it("refuses a record from the wrong worker secret, the wrong tenant or the wrong session", async () => {
    const tenantId = `it-${randomUUID()}`;
    const sessionId = await started(tenantId);
    const record = {
      sessionId, tenantId, endReason: "student", durationSeconds: 1,
      cursorUnitId: "u1", cursorStepId: "s1", cursorCheckpoint: LIMITS.enums.checkpoint[0],
      unitsCompleted: 0, capUsd: null, capHit: false, breakdown: [],
    };
    expect((await end(sessionId, record, "not-the-secret")).status).toBe(401);
    // A latency field the record does not define is refused, not stored.
    expect((await end(sessionId, { ...record, latency: { turns: 1, voiceLoopP50Ms: 1, voiceLoopP95Ms: 1, note: 1 } })).status).toBe(400);
    expect((await end(sessionId, { ...record, tenantId: "someone-else" })).status).toBe(503);
    expect((await end(randomUUID(), record)).status).toBe(403);
    const [session] = (await query<{ ended_at: Date | null }>(
      "SELECT ended_at FROM sessions WHERE id=$1",
      [sessionId],
    ))!;
    expect(session.ended_at).toBeNull();
  });
});

describe.skipIf(process.env.DB_INTEGRATION !== "1")("the learner record", () => {
  const pedagogy = LIMITS.lesson.pedagogy as { learnerRecord: boolean };
  afterEach(() => {
    pedagogy.learnerRecord = false;
  });

  const states = (status: string) => ({
    policyVersion: LIMITS.lesson.pedagogy.policyVersion,
    targets: [{ target_id: "t1", status }],
  });
  const ended = (sessionId: string, tenantId: string, plan: string, status: string, preferences = {}) => ({
    sessionId, tenantId, endReason: "completed", durationSeconds: 60,
    cursorUnitId: "u1", cursorStepId: "s1", cursorCheckpoint: LIMITS.enums.checkpoint[0],
    unitsCompleted: 0, capUsd: null, capHit: false, breakdown: [],
    learnerRecord: { lessonPlanId: plan, targets: states(status), preferences },
  });
  const profile = async (tenantId: string) =>
    (await query<{ targets: unknown; preferences: unknown }>(
      "SELECT targets, preferences FROM learner_profile WHERE tenant_id=$1 AND student_id=$2",
      [tenantId, "stu-9"],
    ))!;

  it("is written at session end only while the flag is on, one entry per lesson plan", async () => {
    const tenantId = `it-${randomUUID()}`;
    const first = await started(tenantId);
    expect((await end(first, ended(first, tenantId, "plan-a", "in_progress"))).status).toBe(204);
    expect(await profile(tenantId)).toEqual([]);

    pedagogy.learnerRecord = true;
    for (const [plan, status, preferences] of [
      ["plan-a", "in_progress", { teachFirst: true }],
      ["plan-b", "unseen", { locale: "hi" }],
      ["plan-a", "assisted", {}],
    ] as const) {
      const sessionId = await started(tenantId);
      expect((await end(sessionId, ended(sessionId, tenantId, plan, status, preferences))).status).toBe(204);
    }
    // A lesson plan's entry is replaced by its newest; the others and the preferences merge.
    expect(await profile(tenantId)).toEqual([
      {
        targets: { "plan-a": states("assisted"), "plan-b": states("unseen") },
        preferences: { teachFirst: true, locale: "hi" },
      },
    ]);
  });

  it("is read by the next session's worker with its launch, only while the flag is on", async () => {
    const tenantId = `it-${randomUUID()}`;
    const plan = launchFixture.lessonPlanId;
    await query("INSERT INTO learner_profile(tenant_id,student_id,targets,preferences) VALUES($1,$2,$3,$4)", [
      tenantId, "stu-9", JSON.stringify({ [plan]: states("in_progress"), other: states("unseen") }),
      JSON.stringify({ teachFirst: true }),
    ]);
    const sessionId = await started(tenantId);
    const handoff = AgentDispatchHandoffSchema.parse({
      contractVersion: LIMITS.session.launchContractVersion, sessionId, tenantId, studentId: "stu-9",
      launch: { ...launchFixture, student: { id: "stu-9" } },
    });
    await saveSessionContext(handoff, randomUUID(), "a".repeat(64));
    const read = () =>
      contextRoute(
        new Request(`https://tutor.test/api/session/${sessionId}/context?tenantId=${tenantId}`, {
          headers: { Authorization: `Bearer ${workerSecret()}` },
        }),
        { params: Promise.resolve({ sessionId }) },
      );
    expect(await (await read()).json()).not.toHaveProperty("learnerRecord");
    pedagogy.learnerRecord = true;
    const response = await read();
    expect(response.status).toBe(200);
    const body = await response.json();
    expect(body.studentId).toBe("stu-9");
    expect(body.learnerRecord).toEqual({ targets: states("in_progress"), preferences: { teachFirst: true } });
  });
});
