import { beforeEach, expect, it, vi } from "vitest";
import { decodeJwt } from "jose";
import { LaunchPayloadSchema, LIMITS } from "@tutor/contracts";
import example from "@/tests/fixtures/tcy-demo-handoff.json";

const state = vi.hoisted(() => ({ sessionId: "6c233faf-ffdb-4903-a38a-e498f9182383", authorized: true, expiresAt: Math.floor(Date.now() / 1000) + 60, active: true, uploaded: false, dispatched: 0, reopened: [] as string[], lessonStatus: null as null | { state: "preparing" | "ready" | "failed"; error?: string } }));
vi.mock("@/lib/auth/sessionAccess", () => ({ readSessionAccess: async () => state.authorized ? { sessionId: state.sessionId, tenantId: "tenant", studentId: "example-student", expiresAt: state.expiresAt } : null }));
vi.mock("@/lib/db/sessionContext", () => ({
  loadSessionContext: async () => state.active ? ({ studentId: "example-student", launch: { ...LaunchPayloadSchema.parse(example), ...(state.uploaded ? { lesson: { lessonId: "upload-abc", version: "a".repeat(64) } } : {}) } }) : null,
  loadLessonStatus: async () => state.lessonStatus,
}));
vi.mock("@/lib/livekit/durableDispatch", () => ({ ensureTutorDispatch: async () => { state.dispatched += 1; } }));
vi.mock("@/lib/db/checkpoints", () => ({ reopenSession: async (sessionId: string) => { state.reopened.push(sessionId); return false; } }));
vi.mock("@/lib/config", () => ({ serverEnv: { LIVEKIT_API_KEY: "testkey", LIVEKIT_API_SECRET: "test-secret-for-bootstrap-only-0000" }, livekitUrlForClient: () => "wss://tutor.test" }));
const { GET } = await import("@/app/api/session/[sessionId]/bootstrap/route");
beforeEach(() => { state.authorized = true; state.active = true; state.expiresAt = Math.floor(Date.now() / 1000) + 60; state.uploaded = false; state.lessonStatus = null; });
it("a session with no pinned lesson is ready at once; a pinned lesson waits for the worker's word", async () => {
  const read = async () => (await GET(new Request("https://tutor.test"), { params: Promise.resolve({ sessionId: state.sessionId }) })).json();
  expect((await read()).lessonStatus).toEqual({ state: "ready" });
  state.uploaded = true;
  expect((await read()).lessonStatus).toEqual({ state: "preparing" });
  state.lessonStatus = { state: "failed", error: "the document has no readable text to teach" };
  expect((await read()).lessonStatus).toEqual({ state: "failed", error: "The document has no text the tutor can read." });
  state.lessonStatus = { state: "ready" };
  expect((await read()).lessonStatus).toEqual({ state: "ready" });
  // A pinned lesson is durable: every bootstrap makes sure a tutor is dispatched, so a
  // learner who comes back after the worker died gets one that resumes the lesson. A
  // lesson whose preparation failed gets none: nothing teaches around a failed prepare.
  expect(state.dispatched).toBe(2);
});
it("passes a failure on to the learner only in words of ours, never the worker's own", async () => {
  const read = async () => (await GET(new Request("https://tutor.test"), { params: Promise.resolve({ sessionId: state.sessionId }) })).json();
  state.uploaded = true;
  const said = async (error: string) => { state.lessonStatus = { state: "failed", error }; return (await read()).lessonStatus; };
  expect(await said("the lesson failed 2 check(s): s3.step2: engage needs an expected answer 'went'")).toEqual({ state: "failed", error: "Part of the document did not pass the checks every lesson must pass before it is taught." });
  expect(await said("the document's tasks cannot be prepared: Task 1 has no answer key")).toEqual({ state: "failed", error: "Part of the document did not pass the checks every lesson must pass before it is taught." });
  expect(await said("the lesson's audio M1 could not be read from storage")).toEqual({ state: "failed", error: "A picture or recording the lesson uses could not be loaded." });
  expect(await said("this lesson is still being prepared; try again shortly")).toEqual({ state: "failed", error: "It is still being prepared for another learner." });
  // A key name, an exception, a host: the learner is told only that it could not be prepared.
  for (const internal of ["DEEPSEEK_API_KEY is required to compile a lesson", "KeyError: 'answer'", "connect ECONNREFUSED 10.0.0.4:5432", ""]) {
    expect(await said(internal)).toEqual({ state: "failed" });
  }
  // A state that is not a failure carries no text at all.
  state.lessonStatus = { state: "ready", error: "leftover" };
  expect((await read()).lessonStatus).toEqual({ state: "ready" });
});
it("refuses a bootstrap without a session cookie", async () => {
  state.authorized = false;
  expect((await GET(new Request("https://tutor.test"), { params: Promise.resolve({ sessionId: state.sessionId }) })).status).toBe(401);
});
it("refuses a cookie for a different session", async () => {
  expect((await GET(new Request("https://tutor.test"), { params: Promise.resolve({ sessionId: "other" }) })).status).toBe(401);
});
it("returns a scoped microphone token without curriculum or answer keys", async () => {
  const response = await GET(new Request("https://tutor.test"), { params: Promise.resolve({ sessionId: state.sessionId }) });
  expect(response.status).toBe(200);
  const body = await response.json();
  expect(body.launch).toBeUndefined();
  expect(body.questions).toBeUndefined();
  expect(body.lessonTitle).toBe(example.topicTitle);
  expect(body.lessonAssets).toBeUndefined();
  const token = decodeJwt(body.livekitToken);
  expect(token.exp).toBeLessThanOrEqual(state.expiresAt);
  expect(token.video).toMatchObject({ room: `tenant_tenant__sess_${state.sessionId}`, canPublishSources: ["microphone"] });
  expect(response.headers.get("cache-control")).toBe("no-store");
});
it("does not extend an expired session through bootstrap", async () => {
  state.expiresAt = Math.floor(Date.now() / 1000) - 1;
  expect((await GET(new Request("https://tutor.test"), { params: Promise.resolve({ sessionId: state.sessionId }) })).status).toBe(401);
});
it("asks for the learner's own session to be reopened before it is loaded, so a lesson that stopped can go on", async () => {
  state.reopened = [];
  expect((await GET(new Request("https://tutor.test"), { params: Promise.resolve({ sessionId: state.sessionId }) })).status).toBe(200);
  expect(state.reopened).toEqual([state.sessionId]);
  // A cookie for another session reopens nothing.
  await GET(new Request("https://tutor.test"), { params: Promise.resolve({ sessionId: "other" }) });
  expect(state.reopened).toEqual([state.sessionId]);
});
it("does not mint a token for an ended or expired durable context", async () => {
  state.active = false;
  expect((await GET(new Request("https://tutor.test"), { params: Promise.resolve({ sessionId: state.sessionId }) })).status).toBe(404);
});

