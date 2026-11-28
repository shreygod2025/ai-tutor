import { randomUUID } from "node:crypto";
import { beforeEach, expect, it, vi } from "vitest";
import { LIMITS } from "@tutor/contracts";

const saved = vi.hoisted(() => ({ calls: [] as unknown[], found: true }));
vi.mock("@/lib/config", () => ({ serverEnv: { WORKER_SHARED_SECRET: "worker-test-only" } }));
vi.mock("@/lib/db/sessionContext", () => ({
  saveLessonStatus: async (...args: unknown[]) => { saved.calls.push(args); return saved.found; },
}));
const { POST } = await import("@/app/api/internal/session/[sessionId]/lesson/route");

const sessionId = randomUUID();
const post = (body: unknown, token = "worker-test-only") =>
  POST(new Request("https://tutor.test", { method: "POST", headers: { authorization: `Bearer ${token}`, "content-type": "application/json" }, body: JSON.stringify(body) }), { params: Promise.resolve({ sessionId }) });

beforeEach(() => { saved.calls = []; saved.found = true; });

it("only the worker may report a lesson's status", async () => {
  expect((await post({ tenantId: "t", status: "ready" }, "someone-else")).status).toBe(401);
  expect(saved.calls).toEqual([]);
});

it("stores ready, and failed with its reason, on the session context", async () => {
  expect((await post({ tenantId: "t", status: "ready" })).status).toBe(200);
  expect((await post({ tenantId: "t", status: "failed", error: "no readable text" })).status).toBe(200);
  expect(saved.calls).toEqual([
    [sessionId, "t", { state: "ready" }],
    [sessionId, "t", { state: "failed", error: "no readable text" }],
  ]);
});

it("refuses an unknown status, an over-long reason, or an unknown session", async () => {
  expect((await post({ tenantId: "t", status: "teaching" })).status).toBe(400);
  expect((await post({ tenantId: "t", status: "failed", error: "x".repeat(LIMITS.session.lessonStatus.maxErrorChars + 1) })).status).toBe(400);
  saved.found = false;
  expect((await post({ tenantId: "t", status: "ready" })).status).toBe(404);
});
