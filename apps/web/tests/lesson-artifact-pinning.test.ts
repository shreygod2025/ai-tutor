import { LIMITS } from "@tutor/contracts";
import { beforeEach, expect, it, vi } from "vitest";
import { completeLesson, sessionLesson } from "@/lib/lessons/repository";

const db = vi.hoisted(() => ({ query: vi.fn() }));
vi.mock("@/lib/db/client", () => ({ query: db.query, isDatabaseConfigured: () => true }));

beforeEach(() => db.query.mockReset());

/** A session's worker claims under its session id. */
const SESSION = "6f1c2a3b-4d5e-4f60-8a7b-9c0d1e2f3a4b";

const done = {
  tenantId: "tenant", lessonId: "reading", version: "version", owner: SESSION,
  status: "ready" as const, blueprint: { title: "The artifact just completed" },
};

it("writes the plan in the statement that completes it, then pins the preparing session to that plan", async () => {
  db.query
    .mockResolvedValueOnce([{ plan_id: "plan-1" }])
    .mockResolvedValueOnce([{ plan_id: "plan-1" }])
    .mockResolvedValueOnce([{ plan_id: "plan-1" }]);
  expect(await completeLesson(done)).toBe(true);
  // No reread of the shared row: it may already be preparing again.
  const [completing] = db.query.mock.calls[0];
  expect(completing).toMatch(/WITH done AS \(\s*UPDATE lessons/);
  expect(completing).toMatch(/INSERT INTO lesson_plans[\s\S]*FROM done d/);
  // A session is pinned once: only one with no plan, or with one of a shape no longer taught.
  expect(db.query.mock.calls[1][0]).toMatch(/UPDATE session_lessons s SET plan_id=\$5/);
  expect(db.query.mock.calls[1][0]).toMatch(/NOT EXISTS \(SELECT 1 FROM lesson_plans p WHERE p\.id=s\.plan_id AND/);
  // By the primary key: the owner is compared as a uuid, never the column cast to text.
  expect(db.query.mock.calls[1][0]).toMatch(/s\.session_id=\$1::uuid/);
  expect(db.query.mock.calls[1][0]).not.toMatch(/session_id::text/);
  expect(db.query.mock.calls[1][1]).toEqual([
    SESSION, "tenant", "reading", "version", "plan-1", String(LIMITS.lesson.blueprintSchemaVersion),
  ]);
  // The topic moves to it only through the promotion rule.
  expect(db.query.mock.calls[2][0]).toMatch(/INSERT INTO topic_current/);
  expect(db.query).toHaveBeenCalledTimes(3);
});

it("pins no session for a prepare job, whose owner is not a session id", async () => {
  db.query
    .mockResolvedValueOnce([{ plan_id: "plan-1" }])
    .mockResolvedValueOnce([])
    .mockResolvedValueOnce([{ plan_id: "plan-1" }]);
  expect(await completeLesson({ ...done, owner: "prepare-job-1" })).toBe(true);
  expect(db.query.mock.calls[1][1][0]).toBeNull();
});

it("writes no plan and moves no topic for a preparation that failed", async () => {
  db.query.mockResolvedValueOnce([{ plan_id: null }]);
  expect(await completeLesson({ ...done, status: "failed", blueprint: undefined, error: "no text" })).toBe(true);
  // A failure keeps the version's last plan: the blueprint is only replaced by a ready one,
  // and the failure counts against the compiler it was for.
  expect(db.query.mock.calls[0][0]).toMatch(/blueprint=CASE WHEN \$5=\$9 THEN \$6::jsonb ELSE blueprint END/);
  expect(db.query.mock.calls[0][0]).toMatch(/failures=CASE WHEN \$5=\$9 THEN 0 ELSE failures\+1 END/);
  expect(db.query).toHaveBeenCalledTimes(1);
});

it("builds notes from the plan the session is pinned to, by the scoped reader", async () => {
  const pinned = { blueprint: { title: "The lesson this session heard" } };
  db.query.mockResolvedValueOnce([{ lesson: pinned }]);
  expect(await sessionLesson("session", "tenant")).toBe(pinned);
  expect(db.query.mock.calls[0][0]).toMatch(/FROM lesson_plans p WHERE p\.id=s\.plan_id/);
  expect(db.query.mock.calls[0][1]).toEqual(["session", "tenant"]);
});
