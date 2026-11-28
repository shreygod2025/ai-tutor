import { randomUUID } from "node:crypto";
import { beforeEach, expect, it, vi } from "vitest";
import { LIMITS } from "@tutor/contracts";

const journal = vi.hoisted(() => ({ calls: [] as unknown[][], found: true }));
vi.mock("@/lib/config", () => ({ serverEnv: { WORKER_SHARED_SECRET: "worker-test-only" } }));
vi.mock("@/lib/db/turns", async () => {
  const { ServiceError } = await import("@/lib/lessons/http");
  return {
    appendTurns: async (...args: unknown[]) => {
      if (!journal.found) throw new ServiceError("session_not_found", 404);
      journal.calls.push(args);
      return { accepted: (args[2] as unknown[]).length, duplicates: 0, conflicts: [] };
    },
  };
});
const { POST } = await import("@/app/api/internal/session/[sessionId]/turns/route");

const sessionId = randomUUID();
const post = (body: unknown, { token = "worker-test-only", id = sessionId as string } = {}) =>
  POST(
    new Request("https://tutor.test", {
      method: "POST",
      headers: { authorization: `Bearer ${token}`, "content-type": "application/json" },
      body: JSON.stringify(body),
    }),
    { params: Promise.resolve({ sessionId: id }) },
  );

const LONG = "I think the speaker pauses because ".repeat(400).trim();
const learner = { turnId: 7, seq: 0, at: "2026-11-03T10:00:00.000Z", role: "learner", kind: "said", text: LONG, spoken: true };
const tutor = {
  turnId: 7, seq: 1, at: "2026-11-03T10:00:04.000Z", role: "tutor", kind: "generated",
  text: "Good point [[k1]]. What else?", heard: "Good point.", spoken: true, interrupted: true,
  beat: "grade", targetId: "s1", stage: "teach", verdict: "partial", action: "elicit",
  latencyMs: { queueWait: 0, decidedToHeard: 1810 },
};

beforeEach(() => {
  journal.calls = [];
  journal.found = true;
});

it("only the worker may append to a session's journal", async () => {
  expect((await post({ tenantId: "t", turns: [learner] }, { token: "someone-else" })).status).toBe(401);
  expect(journal.calls).toEqual([]);
});

it("stores a batch whole, the learner's words never clipped", async () => {
  const response = await post({ tenantId: "t", turns: [learner, tutor] });
  expect(response.status).toBe(200);
  expect(await response.json()).toEqual({ accepted: 2, duplicates: 0, conflicts: [] });
  expect(journal.calls).toEqual([[sessionId, "t", [learner, tutor]]]);
  expect((journal.calls[0][2] as { text: string }[])[0].text).toBe(LONG);
});

it("refuses a kind that is not its role's, a repeated key, an empty or oversized batch", async () => {
  expect((await post({ tenantId: "t", turns: [{ ...learner, kind: "generated" }] })).status).toBe(400);
  expect((await post({ tenantId: "t", turns: [{ ...tutor, kind: "typed" }] })).status).toBe(400);
  expect((await post({ tenantId: "t", turns: [learner, { ...learner }] })).status).toBe(400);
  expect((await post({ tenantId: "t", turns: [] })).status).toBe(400);
  const many = Array.from({ length: LIMITS.session.journal.maxBatchTurns + 1 }, (_, seq) => ({ ...learner, text: "yes", seq }));
  expect((await post({ tenantId: "t", turns: many })).status).toBe(400);
  expect((await post({ tenantId: "t", turns: [{ ...learner, extra: 1 }] })).status).toBe(400);
  expect((await post({ tenantId: "t", turns: [learner] }, { id: "not-a-uuid" })).status).toBe(400);
  expect(journal.calls).toEqual([]);
});

it("answers 404 for a session that is not the tenant's or was erased", async () => {
  journal.found = false;
  const response = await post({ tenantId: "t", turns: [learner] });
  expect(response.status).toBe(404);
  expect((await response.json()).code).toBe("session_not_found");
});
