/**
 * A learner opens a lesson by its id: the stored lesson is what is taught, the session is
 * pinned to the version it started on, and the launch cannot replace what is stored.
 */
import { createHash } from "node:crypto";

import { SignJWT } from "jose";
import { afterAll, beforeEach, describe, expect, it, vi } from "vitest";

import { canonicalLaunchJson, LIMITS, SessionErrorBodySchema } from "@tutor/contracts";

const VERSION = "c".repeat(64);
const [PREPARING, READY] = LIMITS.enums.lessonStatus;

const state = vi.hoisted(() => ({
  lessons: new Map<string, Record<string, unknown>>(),
  pins: [] as (string | null)[][],
  registered: [] as Record<string, unknown>[],
  replanned: [] as string[],
  replanRefused: false,
  lastHandoff: null as null | { launch: Record<string, any> },
  running: 0,
}));

function row(lessonId: string, status: string) {
  return {
    tenant_id: "tcy-local",
    lesson_id: lessonId,
    version: VERSION,
    title: "Repeat Sentence",
    category_id: "100140",
    category_name: "pte",
    locale: "en",
    source_url: null,
    status,
    sources: [
      {
        id: "page-1",
        title: "Page 1",
        text: "You hear one sentence once. {{media:M1}} Repeat it in meaning groups.",
        media: [{ id: "M1", kind: "audio", assetId: "a1", title: "Play Audio 1", about: "", mimeType: "audio/mpeg", sha256: "d".repeat(64) }],
      },
    ],
    blueprint: null,
    error: null,
    lease_owner: null,
    attempt_count: 0,
  };
}

vi.mock("@/lib/lessons/repository", async (original) => ({
  ...(await original<typeof import("@/lib/lessons/repository")>()),
  // A ready lesson is taught from its current plan; one still preparing is prepared by its
  // session. A row marked `outdated` has a current plan of a shape the worker no longer teaches.
  topicPlan: async (tenantId: string, lessonId: string) => {
    const lesson = state.lessons.get(`${tenantId}/${lessonId}`);
    if (lesson?.status !== "ready" && !lesson?.outdated) return null;
    const { LIMITS } = await import("@tutor/contracts");
    return {
      lesson,
      document: null,
      plan: {
        id: `plan-${lessonId}`, tenant_id: tenantId, topic_id: lessonId, version: lesson.version, document_id: null,
        compiler_version: LIMITS.lesson.compilerVersion, title: lesson.title, locale: lesson.locale,
        sources: lesson.sources,
        blueprint: lesson.outdated
          ? { title: lesson.title, segments: [] }
          : { schemaVersion: LIMITS.lesson.blueprintSchemaVersion, title: lesson.title },
      },
    };
  },
  preparingLesson: async (tenantId: string, lessonId: string) => {
    const lesson = state.lessons.get(`${tenantId}/${lessonId}`);
    return lesson?.status === "preparing" ? lesson : null;
  },
  latestLesson: async (tenantId: string, lessonId: string) => state.lessons.get(`${tenantId}/${lessonId}`) ?? null,
  bindSessionLesson: async (...pin: string[]) => {
    state.pins.push(pin);
  },
}));

// Planning a topic again is the repository's (lesson-store.integration.test.ts): here it
// sets the version preparing, or is refused.
vi.mock("@/lib/lessons/replan", () => ({
  refreshInBackground: () => undefined,
  ensureCurrentPlan: async (tenantId: string, topicId: string) => {
    state.replanned.push(topicId);
    const lesson = state.lessons.get(`${tenantId}/${topicId}`);
    if (!lesson || state.replanRefused) return false;
    lesson.status = "preparing";
    return true;
  },
}));

vi.mock("@/lib/lessons/registerLesson", async (original) => ({
  ...(await original<typeof import("@/lib/lessons/registerLesson")>()),
  fetchLessonPdf: async () => new Uint8Array([1]),
  registerLesson: async (input: Record<string, unknown>) => {
    state.registered.push(input);
    return { lesson: row(String(input.lessonId), "preparing"), document: null };
  },
}));

vi.mock("@/lib/storage/storage", () => ({ getStorage: () => ({}) }));

vi.mock("@/lib/auth/jtiReplayStore", async () => {
  const { createHash: hash } = await import("node:crypto");
  return {
    bodyDigest: (raw: string) => hash("sha256").update(raw).digest("hex"),
    claimJti: async () => "claimed",
  };
});

vi.mock("@/lib/livekit/mintRoomToken", () => ({
  mintLiveKitRoom: async (opts: { sessionId: string; tenantId: string; identity: string; handoff: { launch: Record<string, any> } }) => {
    state.lastHandoff = opts.handoff;
    return {
      roomName: `tutor-${opts.tenantId}-${opts.sessionId}`,
      livekitUrl: "ws://127.0.0.1:7880",
      token: "livekit-room-token",
      identity: opts.identity,
      expiresAt: Math.floor(Date.now() / 1000) + LIMITS.livekit.tokenTtlSeconds,
    };
  },
}));
vi.mock("@/lib/db/sessionContext", () => ({ saveSessionContext: vi.fn(async () => undefined) }));
vi.mock("@/lib/db/sessions", () => ({
  insertSessionRecord: async () => true,
  countRunningSessions: async () => state.running,
}));
vi.mock("@/lib/auth/rateLimit", () => ({ allowSessionInit: async () => true }));

vi.stubEnv("PLATFORM_JWT_HS_SECRET", "route-test-hs-secret-0123456789-0123456789-0123456789-abcdef");
vi.stubEnv("PLATFORM_JWT_ISSUER", "https://tcy.test");
vi.stubEnv("PLATFORM_JWT_AUDIENCE", "ai-language-tutor");
vi.stubEnv("PLATFORM_JWT_JWKS_URL", undefined);
afterAll(() => vi.unstubAllEnvs());

const { POST } = await import("@/app/api/session/initialize/route");
const { POST: FORM } = await import("@/app/api/session/launch/route");

const LAUNCH = {
  contractVersion: LIMITS.lesson.launchContractVersion,
  categoryId: "100140",
  categoryName: "pte",
  topicId: "pte-repeat-sentence",
  topicName: "Repeat Sentence",
  plannerSessionId: "planner-77",
  durationMinutes: 15,
  student: { id: "stu-9", name: "Asha Rao" },
};

const sha = (launch: unknown) =>
  createHash("sha256").update(canonicalLaunchJson(launch)).digest("hex");

async function token(launch: Record<string, any> = LAUNCH, overrides: Record<string, unknown> = {}) {
  const now = Math.floor(Date.now() / 1000);
  return new SignJWT({
    sub: launch.student.id,
    sid: launch.plannerSessionId,
    org: "tcy-local",
    role: "student",
    mode: "teach",
    topicId: launch.topicId,
    locale: "en",
    launchSha256: sha(launch),
    ...overrides,
  })
    .setProtectedHeader({ alg: "HS256" })
    .setIssuer("https://tcy.test")
    .setAudience("ai-language-tutor")
    .setIssuedAt(now)
    .setExpirationTime(now + LIMITS.jwt.maxTtlSeconds)
    .setJti(createHash("sha256").update(String(Math.random())).digest("hex"))
    .sign(new TextEncoder().encode(process.env.PLATFORM_JWT_HS_SECRET));
}

function post(body: unknown): Request {
  return new Request("https://tutor.test/api/session/initialize", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: JSON.stringify(body),
  });
}

beforeEach(() => {
  state.lessons.clear();
  state.pins.length = 0;
  state.registered.length = 0;
  state.replanned.length = 0;
  state.replanRefused = false;
  state.lastHandoff = null;
  state.running = 0;
});

describe("a lesson launch", () => {
  it("teaches the topic's current plan and pins the session to it", async () => {
    state.lessons.set("tcy-local/pte-repeat-sentence", row("pte-repeat-sentence", READY));
    const response = await POST(post({ platformToken: await token(), launch: LAUNCH }));
    expect(response.status).toBe(200);
    const body = await response.json();
    expect(body.lessonPlanId).toBe(LAUNCH.topicId);
    expect(body.studentFirstName).toBe("Asha");
    expect(body.lessonTitle).toBe("Repeat Sentence");
    // Even a stored lesson that is ready waits for this session's worker to load it.
    expect(body.lessonStatus).toEqual({ state: PREPARING });

    const launch = state.lastHandoff!.launch;
    expect(launch.lesson).toEqual({ lessonId: LAUNCH.topicId, version: VERSION });
    expect(launch.sessionDuration).toEqual({
      value: LAUNCH.durationMinutes * LIMITS.session.secondsPerMinute,
      unit: "seconds",
    });
    // The document's text stays in the lesson row: the launch names the lesson and the learner.
    expect(launch.topicTitle).toBe("Repeat Sentence");
    expect(JSON.stringify(launch)).not.toContain("{{media:");
    expect(Object.keys(launch)).not.toContain("curriculum");
    // Pinned to the version and to the topic's current plan by reference.
    expect(state.pins).toEqual([[body.sessionId, "tcy-local", LAUNCH.topicId, VERSION, `plan-${LAUNCH.topicId}`]]);
    expect(state.registered).toEqual([]);
    expect(state.replanned).toEqual([]);
  });

  it("never pins a session to a plan of an older shape: the topic is planned again and the session prepares it", async () => {
    state.lessons.set("tcy-local/pte-repeat-sentence", { ...row("pte-repeat-sentence", READY), outdated: true });
    const response = await POST(post({ platformToken: await token(), launch: LAUNCH }));
    expect(response.status).toBe(200);
    const body = await response.json();
    expect(body.lessonStatus).toEqual({ state: PREPARING });
    expect(state.replanned).toEqual([LAUNCH.topicId]);
    // The version, with no plan: the claim pins the new plan once it is ready.
    expect(state.pins).toEqual([[body.sessionId, "tcy-local", LAUNCH.topicId, VERSION, null]]);
    expect(state.registered).toEqual([]);
  });

  it("403 when a plan of an older shape cannot be planned again", async () => {
    state.lessons.set("tcy-local/pte-repeat-sentence", { ...row("pte-repeat-sentence", READY), outdated: true });
    state.replanRefused = true;
    const response = await POST(post({ platformToken: await token(), launch: LAUNCH }));
    expect(response.status).toBe(403);
    expect(SessionErrorBodySchema.parse(await response.json()).code).toBe("lesson_plan_not_available");
    expect(state.pins).toEqual([]);
    expect(state.lastHandoff).toBeNull();
  });

  it("arrives as TCY's browser form and lands on the session page", async () => {
    state.lessons.set("tcy-local/pte-repeat-sentence", row("pte-repeat-sentence", READY));
    const form = new URLSearchParams({ platformToken: await token(), launch: JSON.stringify(LAUNCH) });
    const response = await FORM(
      new Request("https://tutor.test/api/session/launch", {
        method: "POST",
        headers: { "content-type": "application/x-www-form-urlencoded" },
        body: form.toString(),
      }),
    );
    expect(response.status).toBe(303);
    expect(response.headers.get("location")).toContain(state.pins[0][0]);
  });

  it("publishes the lesson from the launch's PDF when it was never published", async () => {
    const launch = { ...LAUNCH, pdfUrl: "https://www.tcyonline.com/lessons/repeat-sentence.pdf" };
    const response = await POST(post({ platformToken: await token(launch), launch }));
    expect(response.status).toBe(200);
    expect(state.registered).toHaveLength(1);
    expect(state.registered[0]).toMatchObject({
      tenantId: "tcy-local",
      lessonId: LAUNCH.topicId,
      title: LAUNCH.topicName,
      categoryId: LAUNCH.categoryId,
      categoryName: LAUNCH.categoryName,
      sourceUrl: launch.pdfUrl,
    });
    expect(state.lastHandoff!.launch.lesson.version).toBe(VERSION);
  });

  it("never re-reads the PDF of a lesson that is already stored", async () => {
    state.lessons.set("tcy-local/pte-repeat-sentence", row("pte-repeat-sentence", PREPARING));
    const launch = { ...LAUNCH, pdfUrl: "https://www.tcyonline.com/lessons/another.pdf" };
    expect((await POST(post({ platformToken: await token(launch), launch }))).status).toBe(200);
    expect(state.registered).toEqual([]);
  });

  it("403 when the lesson was never published and the launch names no PDF", async () => {
    const response = await POST(post({ platformToken: await token(), launch: LAUNCH }));
    expect(response.status).toBe(403);
    expect(SessionErrorBodySchema.parse(await response.json()).code).toBe("lesson_plan_not_available");
    expect(state.lastHandoff).toBeNull();
  });

  it("403 when the launch was changed after the token was signed", async () => {
    state.lessons.set("tcy-local/pte-repeat-sentence", row("pte-repeat-sentence", READY));
    const longer = { ...LAUNCH, durationMinutes: LAUNCH.durationMinutes + 10 };
    const response = await POST(post({ platformToken: await token(LAUNCH), launch: longer }));
    expect(response.status).toBe(403);
    expect(state.lastHandoff).toBeNull();
  });

  it("403 when the token is for another lesson or another learner", async () => {
    state.lessons.set("tcy-local/pte-repeat-sentence", row("pte-repeat-sentence", READY));
    const otherLesson = await token(LAUNCH, { topicId: "another-lesson" });
    expect((await POST(post({ platformToken: otherLesson, launch: LAUNCH }))).status).toBe(403);
    const otherLearner = await token(LAUNCH, { sub: "stu-10" });
    expect((await POST(post({ platformToken: otherLearner, launch: LAUNCH }))).status).toBe(403);
  });

  it("400 when the launch names another category than the topic was published under", async () => {
    state.lessons.set("tcy-local/pte-repeat-sentence", row("pte-repeat-sentence", READY));
    const wrongExam = { ...LAUNCH, categoryId: "999999", categoryName: "ielts" };
    const response = await POST(post({ platformToken: await token(wrongExam), launch: wrongExam }));
    expect(response.status).toBe(400);
    expect(SessionErrorBodySchema.parse(await response.json()).code).toBe("malformed_request");
    expect(state.lastHandoff).toBeNull();
  });

  it("429 once the tenant has as many lessons running as it may", async () => {
    state.lessons.set("tcy-local/pte-repeat-sentence", row("pte-repeat-sentence", READY));
    state.running = LIMITS.rateLimit.maxConcurrentSessionsPerTenant - 1;
    expect((await POST(post({ platformToken: await token(), launch: LAUNCH }))).status).toBe(200);
    state.running = LIMITS.rateLimit.maxConcurrentSessionsPerTenant;
    state.lastHandoff = null;
    const response = await POST(post({ platformToken: await token(), launch: LAUNCH }));
    expect(response.status).toBe(429);
    expect(SessionErrorBodySchema.parse(await response.json()).code).toBe("rate_limited");
    expect(state.lastHandoff).toBeNull();
  });

  it("another tenant's token cannot open this tenant's lesson", async () => {
    state.lessons.set("tcy-local/pte-repeat-sentence", row("pte-repeat-sentence", READY));
    const foreign = await token(LAUNCH, { org: "someone-else" });
    expect((await POST(post({ platformToken: foreign, launch: LAUNCH }))).status).toBe(403);
  });
});
