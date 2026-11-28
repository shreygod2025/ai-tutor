/**
 * The operator's route for the demo lessons (`/api/internal/lessons/demo`, called by
 * `scripts/prepare-demo-lessons.mjs` with the worker's secret): it lists each catalogue
 * lesson with its preparation, and registers one exactly as the home page's Start does,
 * so a worker prepares it ahead.
 */
import { createHash } from "node:crypto";

import { beforeEach, describe, expect, it, vi } from "vitest";
import { LIMITS } from "@tutor/contracts";

const [PREPARING, READY] = LIMITS.enums.lessonStatus;
const SECRET = "demo-prepare-test-secret";

const state = vi.hoisted(() => ({
  found: null as null | { status: string; error: string | null },
  stalled: false,
  dispatched: [] as unknown[],
  registered: [] as { bytes: Uint8Array; title?: string }[],
  registeredStatus: "preparing",
}));

vi.mock("@/lib/config", () => ({
  serverEnv: { WORKER_SHARED_SECRET: "demo-prepare-test-secret" },
}));
vi.mock("@/lib/lessons/repository", async (original) => ({
  ...(await original<typeof import("@/lib/lessons/repository")>()),
  findLesson: async () => state.found,
  takeStalledPrepare: async () => state.stalled,
}));
vi.mock("@/lib/lessons/dispatchPrepare", () => ({
  dispatchPrepare: async (job: unknown) => {
    state.dispatched.push(job);
    return true;
  },
}));
vi.mock("@/lib/dev/benchLesson", () => ({
  registerBenchLesson: async (source: { bytes: Uint8Array; title?: string }) => {
    state.registered.push(source);
    const version = createHash("sha256").update(source.bytes).digest("hex");
    return {
      lesson: {
        lesson_id: `upload-${version.slice(0, 16)}`,
        version,
        status: state.registeredStatus,
      },
      dispatched: state.registeredStatus === "preparing",
    };
  },
}));

const { GET, POST } = await import("@/app/api/internal/lessons/demo/route");
const { readDemoCatalogue } = await import("@/lib/dev/demoLessons");

function request(init: RequestInit = {}, secret = SECRET): Request {
  return new Request(`https://web.internal${LIMITS.paths.demoLessonPrepare}`, {
    ...init,
    headers: { authorization: `Bearer ${secret}`, "content-type": "application/json" },
  });
}

beforeEach(() => {
  state.found = null;
  state.stalled = false;
  state.dispatched.length = 0;
  state.registered.length = 0;
  state.registeredStatus = PREPARING;
});

describe("the demo lessons' preparation route", () => {
  it("answers only the worker's secret", async () => {
    expect((await GET(request({}, "wrong"))).status).toBe(401);
    expect(
      (
        await POST(
          request({ method: "POST", body: JSON.stringify({ id: "newtons-second-law" }) }, "wrong"),
        )
      ).status,
    ).toBe(401);
    expect(state.registered).toEqual([]);
  });

  it("lists each catalogue lesson with its preparation, null for one never registered", async () => {
    const body = await (await GET(request())).json();
    expect(body.lessons[0]).toMatchObject({ id: "newtons-second-law", status: null, error: null });
    expect(body.lessons[0].version).toMatch(/^[0-9a-f]{64}$/);
    expect(body.lessons[0].lessonId).toBe(`upload-${body.lessons[0].version.slice(0, 16)}`);
    expect(body.lessons[0]).not.toHaveProperty("file");
  });

  it("asks for a worker again for a lesson preparing with nobody preparing it", async () => {
    // One dispatch per catalogue lesson found preparing with nobody preparing it, once.
    const lessons = (await readDemoCatalogue()).length;
    state.found = { status: PREPARING, error: null };
    state.stalled = true;
    await GET(request());
    expect(state.dispatched).toHaveLength(lessons);
    state.found = { status: READY, error: null };
    await GET(request());
    expect(state.dispatched).toHaveLength(lessons);
  });

  it("registers a lesson as the home page's Start does, and says a worker was asked", async () => {
    const response = await POST(
      request({ method: "POST", body: JSON.stringify({ id: "newtons-second-law" }) }),
    );
    expect(response.status).toBe(200);
    expect(await response.json()).toMatchObject({
      id: "newtons-second-law",
      status: PREPARING,
      started: true,
    });
    expect(state.registered[0].title).toBe("Newton's Second Law of Motion");
  });

  it("refuses an id the catalogue does not hold, or a path", async () => {
    for (const id of ["nothing-here", "../../AGENTS.md"]) {
      expect(
        (await POST(request({ method: "POST", body: JSON.stringify({ id }) }))).status,
        id,
      ).toBe(404);
    }
    expect(
      (await POST(request({ method: "POST", body: JSON.stringify({ file: "x.pdf" }) }))).status,
    ).toBe(400);
    expect(state.registered).toEqual([]);
  });
});
