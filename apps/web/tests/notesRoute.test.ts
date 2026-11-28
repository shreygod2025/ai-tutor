/**
 * The notes routes: the learner's, behind the session cookie, and the administrator's,
 * behind the admin token. Both answer the same sheet; neither reaches the object store
 * or the renderer here.
 */
import { randomUUID } from "node:crypto";
import { beforeEach, expect, it, vi } from "vitest";

import { ARTICLES } from "./support/articles";

const state = vi.hoisted(() => ({
  access: null as null | { sessionId: string; tenantId: string; studentId: string; expiresAt: number },
  session: null as null | { userId: string; startedAt: Date; endedAt: Date | null; summary: string | null },
  lesson: null as null | { version: string; blueprint: unknown },
  checkpoint: null as unknown,
  admin: null as null | { org: string; role: string },
}));

vi.mock("@/lib/auth/sessionAccess", () => ({ readSessionAccess: async () => state.access }));
vi.mock("@/lib/auth/adminToken", () => ({
  adminClaims: async () => {
    if (!state.admin) throw new (await import("@/lib/lessons/http")).ServiceError("unauthorized", 401);
    return state.admin;
  },
}));
vi.mock("@/lib/db/sessions", () => ({ readSessionForNotes: async () => state.session }));
vi.mock("@/lib/lessons/repository", () => ({
  sessionLesson: async () => state.lesson,
  lessonAssetStorageKey: (tenantId: string, version: string, assetId: string) => `${tenantId}/${version}/${assetId}`,
}));
vi.mock("@/lib/db/checkpoints", () => ({ readCheckpointSnapshot: async () => state.checkpoint }));
vi.mock("@/lib/db/sessionContext", () => ({ readSessionHandoff: async () => null }));
vi.mock("@/lib/storage/storage", () => ({ getStorage: () => ({ get: async () => null }) }));
vi.mock("@/lib/notes/renderNotes", () => ({
  renderNotesPdf: async (document: { title: string; sections: unknown[] }) => new TextEncoder().encode(`%PDF ${document.title} ${document.sections.length}`),
}));

const { GET: learnerGet } = await import("@/app/api/session/[sessionId]/notes/route");
const { GET: adminGet } = await import("@/app/api/admin/sessions/[sessionId]/notes/route");

const sessionId = randomUUID();
const params = { params: Promise.resolve({ sessionId }) };
const request = () => new Request("https://tutor.test", { headers: { authorization: "Bearer admin" } });

beforeEach(() => {
  state.access = { sessionId, tenantId: "tcy", studentId: "student-1", expiresAt: 9e9 };
  state.session = { userId: "student-1", startedAt: new Date(2026, 9, 9), endedAt: null, summary: null };
  state.lesson = { version: "v".repeat(64), blueprint: ARTICLES };
  state.checkpoint = { lesson: { engine: { said: { s1: ["a"] }, outcomes: {}, known: [], dropped: [], echoes: [], adhocTexts: [] } } };
  state.admin = { org: "tcy", role: "admin" };
});

it("needs the session cookie for this session", async () => {
  state.access = null;
  expect((await learnerGet(request(), params)).status).toBe(401);
  state.access = { sessionId: randomUUID(), tenantId: "tcy", studentId: "student-1", expiresAt: 9e9 };
  expect((await learnerGet(request(), params)).status).toBe(401);
});

it("answers the learner's own session with a PDF of the parts taught so far", async () => {
  const response = await learnerGet(request(), params);
  expect(response.status).toBe(200);
  expect(response.headers.get("content-type")).toBe("application/pdf");
  expect(response.headers.get("content-disposition")).toContain("english-articles-a-an-the-notes.pdf");
  expect(new TextDecoder().decode(await response.arrayBuffer())).toBe("%PDF English Articles: A, An, & The 1");
});

it("is not another learner's to download", async () => {
  state.session = { ...state.session!, userId: "someone-else" };
  const response = await learnerGet(request(), params);
  expect(response.status).toBe(404);
  expect((await response.json()).code).toBe("session_not_found");
});

it("has nothing to give for a session pinned to no prepared lesson", async () => {
  state.lesson = null;
  const response = await learnerGet(request(), params);
  expect(response.status).toBe(404);
  expect((await response.json()).code).toBe("notes_not_available");
});

it("gives an administrator the same sheet for a session in their tenant", async () => {
  const response = await adminGet(request(), params);
  expect(response.status).toBe(200);
  expect(response.headers.get("content-type")).toBe("application/pdf");
  state.admin = null;
  expect((await adminGet(request(), params)).status).toBe(401);
});
