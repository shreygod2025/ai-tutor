/**
 * The per-learner record at the web app: the session-end route stores a lesson's target
 * states in `learner_profile` for the session's own learner, and the session context hands
 * them to the next session's worker; both only while `LIMITS.lesson.pedagogy.learnerRecord`
 * is true. The database is a fake that records each statement.
 */
import { randomUUID } from "node:crypto";

import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { LIMITS } from "@tutor/contracts";

import launch from "./fixtures/tcy-demo-handoff.json";

type Call = { text: string; params: readonly unknown[] };

const db = vi.hoisted(() => ({
  calls: [] as { text: string; params: readonly unknown[] }[],
  handoff: null as unknown,
  profile: [] as { targets: unknown; preferences: unknown }[],
}));

vi.mock("@/lib/config", () => ({ serverEnv: { WORKER_SHARED_SECRET: "worker-test-only" } }));
vi.mock("@/lib/db/client", () => {
  const run = (text: string, params: readonly unknown[] = []) => {
    db.calls.push({ text, params });
    if (text.includes("FOR UPDATE")) return { rows: [{ id: params[0] }], rowCount: 1 };
    if (text.includes("UPDATE sessions SET")) return { rows: [], rowCount: 1 };
    return { rows: [], rowCount: 1 };
  };
  return {
    isDatabaseConfigured: () => true,
    withTransaction: async (fn: (client: unknown) => Promise<unknown>) =>
      fn({ query: async (text: string, params?: readonly unknown[]) => run(text, params) }),
    query: async (text: string, params: readonly unknown[] = []) => {
      db.calls.push({ text, params });
      if (text.includes("FROM session_context")) return db.handoff ? [{ handoff: db.handoff }] : [];
      if (text.includes("FROM learner_profile")) return db.profile;
      return [];
    },
  };
});

const { POST: endRoute } = await import("@/app/api/session/[sessionId]/end/route");
const { GET: contextRoute } = await import("@/app/api/session/[sessionId]/context/route");

const pedagogy = LIMITS.lesson.pedagogy as { learnerRecord: boolean };
const tenantId = "tcy-local";
const planId = launch.lessonPlanId;
const targets = {
  policyVersion: LIMITS.lesson.pedagogy.policyVersion,
  targets: [{ target_id: "t2", status: "in_progress", stage: "guided" }],
};
const preferences = { teachFirst: true, locale: "en" };

function end(sessionId: string, extra: Record<string, unknown>) {
  const record = {
    sessionId,
    tenantId,
    endReason: "completed",
    durationSeconds: 600,
    cursorUnitId: "u1",
    cursorStepId: "s1",
    cursorCheckpoint: LIMITS.enums.checkpoint[0],
    unitsCompleted: 1,
    capUsd: null,
    capHit: false,
    breakdown: [],
    ...extra,
  };
  return endRoute(
    new Request(`https://tutor.test/api/session/${sessionId}/end`, {
      method: "POST",
      headers: { Authorization: "Bearer worker-test-only", "Content-Type": "application/json" },
      body: JSON.stringify(record),
    }),
    { params: Promise.resolve({ sessionId }) },
  );
}

function context(sessionId: string) {
  return contextRoute(
    new Request(`https://tutor.test/api/session/${sessionId}/context?tenantId=${tenantId}`, {
      headers: { Authorization: "Bearer worker-test-only" },
    }),
    { params: Promise.resolve({ sessionId }) },
  );
}

const profileCalls = (): Call[] => db.calls.filter((call) => call.text.includes("learner_profile"));

beforeEach(() => {
  db.calls = [];
  db.profile = [];
  db.handoff = null;
});
afterEach(() => {
  pedagogy.learnerRecord = false;
});

describe("the session-end route", () => {
  const learnerRecord = { lessonPlanId: planId, targets, preferences };

  it("is off by default: a learner record is accepted and nothing is stored", async () => {
    expect(LIMITS.lesson.pedagogy.learnerRecord).toBe(false);
    expect((await end(randomUUID(), { learnerRecord })).status).toBe(204);
    expect(profileCalls()).toEqual([]);
  });

  it("merges the lesson's states into the session's own learner's record when on", async () => {
    pedagogy.learnerRecord = true;
    const sessionId = randomUUID();
    expect((await end(sessionId, { learnerRecord })).status).toBe(204);
    const [upsert] = profileCalls();
    expect(upsert.text).toMatch(/INSERT INTO learner_profile/);
    // The learner is the session's own (sessions.user_id); an erased session writes nothing.
    expect(upsert.text).toMatch(/SELECT tenant_id, user_id/);
    expect(upsert.text).toMatch(/erased_at IS NULL/);
    expect(upsert.text).toMatch(/learner_profile\.targets \|\| EXCLUDED\.targets/);
    expect(upsert.params).toEqual([
      sessionId,
      tenantId,
      planId,
      JSON.stringify(targets),
      JSON.stringify(preferences),
    ]);
    // A record with no learner record stores nothing for the learner.
    db.calls = [];
    expect((await end(randomUUID(), {})).status).toBe(204);
    expect(profileCalls()).toEqual([]);
  });

  it("refuses a learner record past its bounds or with fields it does not define", async () => {
    pedagogy.learnerRecord = true;
    const tooLongId = "p".repeat(LIMITS.session.blueprint.maxIdChars + 1);
    const tooBig = { pad: "x".repeat(LIMITS.materials.checkpoint.maxPayloadBytes) };
    for (const bad of [
      { ...learnerRecord, lessonPlanId: tooLongId },
      { ...learnerRecord, lessonPlanId: "" },
      { ...learnerRecord, targets: tooBig },
      { ...learnerRecord, studentId: "someone-else" },
      { lessonPlanId: planId, targets },
    ])
      expect((await end(randomUUID(), { learnerRecord: bad })).status).toBe(400);
    expect(db.calls).toEqual([]);
  });
});

describe("the session context route", () => {
  const sessionId = randomUUID();
  const handoff = {
    contractVersion: LIMITS.session.launchContractVersion,
    sessionId,
    tenantId,
    studentId: launch.student.id,
    launch,
  };

  it("is off by default: the handoff alone, and the record is never read", async () => {
    db.handoff = handoff;
    db.profile = [{ targets, preferences }];
    const response = await context(sessionId);
    expect(response.status).toBe(200);
    const body = await response.json();
    expect(body).not.toHaveProperty("learnerRecord");
    expect(profileCalls()).toEqual([]);
  });

  it("hands the worker this lesson's saved states and the learner's preferences when on", async () => {
    pedagogy.learnerRecord = true;
    db.handoff = handoff;
    db.profile = [{ targets, preferences }];
    const body = await (await context(sessionId)).json();
    expect(body.learnerRecord).toEqual({ targets, preferences });
    expect(body.sessionId).toBe(sessionId);
    const [read] = profileCalls();
    expect(read.text).toMatch(/targets -> \$3::text/);
    expect(read.params).toEqual([tenantId, launch.student.id, planId]);
  });

  it("answers null states for a learner with no record of this lesson", async () => {
    pedagogy.learnerRecord = true;
    db.handoff = handoff;
    db.profile = [{ targets: null, preferences }];
    expect((await (await context(sessionId)).json()).learnerRecord).toEqual({
      targets: null,
      preferences,
    });
    db.profile = [];
    expect((await (await context(sessionId)).json()).learnerRecord).toEqual({
      targets: null,
      preferences: {},
    });
  });
});
