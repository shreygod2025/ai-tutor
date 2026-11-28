import { afterAll, beforeEach, describe, expect, it, vi } from "vitest";
import { createHash } from "node:crypto";
import { SignJWT } from "jose";

import { LIMITS, SessionErrorBodySchema } from "@tutor/contracts";
import demoLaunch from "@/tests/fixtures/tcy-demo-handoff.json";

/**
 * W2-T04's done bar: "each status is reachable by a test". All six of BP2a
 * section 8's rows are driven through the real route handler here, plus the 200
 * and the 400 the route also answers with, for the normalized launch shape. The
 * lesson launch is `lesson-launch.test.ts`.
 *
 * The four mocked modules are the ones that would otherwise open a socket:
 * Redis, LiveKit, Postgres, and the rate-limit seam whose real counter is W5.
 * Nothing in the route's own decision path is mocked.
 */
const state = vi.hoisted(() => ({
  jtiKeys: new Map<string, string>(),
  jtiThrows: false,
  livekitThrows: false,
  rateLimitAllows: true,
  /** The handoff the last `mintLiveKitRoom` call was asked to dispatch. */
  lastHandoff: null as null | { launch: Record<string, unknown> },
  /** Whether that call said the pinned lesson is still being prepared. */
  lastPreparing: null as null | boolean | undefined,
}));

vi.mock("@/lib/auth/jtiReplayStore", async () => {
  const { createHash: hash } = await import("node:crypto");
  return {
    bodyDigest: (raw: string) => hash("sha256").update(raw).digest("hex"),
    claimJti: async (jti: string, digest: string) => {
      if (state.jtiThrows) {
        throw new Error("ECONNREFUSED");
      }
      const key = hash("sha256").update(jti).digest("hex");
      const stored = state.jtiKeys.get(key);
      if (stored === undefined) {
        state.jtiKeys.set(key, digest);
        return "claimed";
      }
      return stored === digest ? "replay" : "conflict";
    },
  };
});

vi.mock("@/lib/livekit/mintRoomToken", () => ({
  mintLiveKitRoom: async (opts: {
    sessionId: string;
    tenantId: string;
    identity: string;
    handoff: { launch: Record<string, unknown> };
    lessonPreparing?: boolean;
  }) => {
    if (state.livekitThrows) {
      throw new Error("connect ECONNREFUSED 127.0.0.1:7880");
    }
    state.lastHandoff = opts.handoff;
    state.lastPreparing = opts.lessonPreparing;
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
  countRunningSessions: async () => 0,
}));

vi.mock("@/lib/auth/rateLimit", () => ({
  allowSessionInit: async () => state.rateLimitAllows,
}));

// The pin a broker-pinned (upload lane) session gets; the real one writes to Postgres.
vi.mock("@/lib/lessons/repository", async (original) => ({
  ...(await original<typeof import("@/lib/lessons/repository")>()),
  bindSessionLesson: async () => undefined,
}));

vi.stubEnv("PLATFORM_JWT_HS_SECRET", "route-test-hs-secret-0123456789-0123456789-0123456789-abcdef");
vi.stubEnv("PLATFORM_JWT_ISSUER", "https://tcy.test");
vi.stubEnv("PLATFORM_JWT_AUDIENCE", "ai-language-tutor");
vi.stubEnv("PLATFORM_JWT_JWKS_URL", undefined);
afterAll(() => vi.unstubAllEnvs());

const { POST } = await import("@/app/api/session/initialize/route");
const { initializeSession } = await import("@/lib/session/initializeSession");

const SECRET = new TextEncoder().encode(process.env.PLATFORM_JWT_HS_SECRET);
const launch = demoLaunch as unknown as Record<string, unknown>;

async function mintToken(
  overrides: Record<string, unknown> = {},
  secret: Uint8Array = SECRET,
): Promise<string> {
  const now = Math.floor(Date.now() / 1000);
  return new SignJWT({
    sub: "tcy-user-local",
    sid: "tcy-sid-local",
    org: "tcy-local",
    role: "student",
    mode: "teach",
    lessonPlanId: launch.lessonPlanId,
    topicId: launch.topicId,
    locale: "en",
    ...overrides,
  })
    .setProtectedHeader({ alg: "HS256" })
    .setIssuer("https://tcy.test")
    .setAudience("ai-language-tutor")
    .setIssuedAt(now)
    .setExpirationTime(now + LIMITS.jwt.maxTtlSeconds)
    .setJti(
      (overrides.jti as string) ?? createHash("sha256").update(String(Math.random())).digest("hex"),
    )
    .sign(secret);
}

function post(body: unknown): Request {
  return new Request("https://tutor.test/api/session/initialize", {
    method: "POST",
    headers: { "content-type": "application/json" },
    body: typeof body === "string" ? body : JSON.stringify(body),
  });
}

async function errorBodyOf(response: Response) {
  return SessionErrorBodySchema.parse(await response.json());
}

/** The configured model and no speaker: the worker then speaks with the configured one. */
const DEFAULT_PREFERENCES = {
  llmProvider: LIMITS.session.providers.llm.provider,
};

beforeEach(() => {
  state.jtiKeys.clear();
  state.jtiThrows = false;
  state.livekitThrows = false;
  state.rateLimitAllows = true;
  state.lastHandoff = null;
  state.lastPreparing = null;
});

describe("POST /api/session/initialize — the normalized launch", () => {
  it("initializes a teach launch", async () => {
    const response = await POST(post({ platformToken: await mintToken(), launch }));
    expect(response.status).toBe(200);
    const body = await response.json();
    expect(body.tenantId).toBe("tcy-local");
    expect(body.mode).toBe("teach");
    expect(body.lessonPlanId).toBe(launch.lessonPlanId);
    expect(body.lessonTitle).toBe(launch.topicTitle);
    expect(body.studentFirstName).toBe("Aarav");
    // No lesson is pinned, so there is nothing for a worker to prepare.
    expect(body.lessonStatus).toEqual({ state: LIMITS.enums.lessonStatus[1] });
  });

  it("the upload lane's pinned lesson starts out preparing, so the page waits for the worker's word", async () => {
    // The bench upload route pins its own registered lesson and calls this in-process.
    const pinned = { ...launch, lesson: { lessonId: "upload-abc", version: "a".repeat(64) } };
    const response = await initializeSession(post({ platformToken: await mintToken(), launch: pinned }), undefined, { allowLocalContract: true });
    expect(response.status).toBe(200);
    const body = await response.json();
    expect(body.lessonStatus).toEqual({ state: LIMITS.enums.lessonStatus[0] });
    expect(state.lastHandoff?.launch.lesson).toEqual(pinned.lesson);
  });

  it("makes the room of a lesson still being prepared wait for its learner as long as a preparation can take", async () => {
    // The tutor prepares the lesson, or waits for it, alone in the room: the learner joins
    // only once Start lesson is offered. A prepared lesson's room waits the usual time.
    const pinned = { ...launch, lesson: { lessonId: "upload-abc", version: "a".repeat(64) } };
    const preparing = await initializeSession(post({ platformToken: await mintToken(), launch: pinned }), undefined, { allowLocalContract: true });
    expect(preparing.status).toBe(200);
    expect(state.lastPreparing).toBe(true);
    const ready = await initializeSession(post({ platformToken: await mintToken(), launch: pinned }), undefined, { allowLocalContract: true, lessonReady: true });
    expect(ready.status).toBe(200);
    expect(state.lastPreparing).toBe(false);
    expect((await POST(post({ platformToken: await mintToken(), launch }))).status).toBe(200);
    expect(state.lastPreparing).toBe(false);
  });

  it("400 when a request carries a lesson reference: the server resolves it, never a caller", async () => {
    const pinned = { ...launch, lesson: { lessonId: "pte-repeat-sentence", version: "a".repeat(64) } };
    const response = await POST(post({ platformToken: await mintToken(), launch: pinned }));
    expect(response.status).toBe(400);
    expect((await errorBodyOf(response)).code).toBe("malformed_request");
    expect(state.lastHandoff).toBeNull();
  });

  it("dispatches no page text, sources or question bank: the launch names the lesson only", async () => {
    const padded = { ...launch, blueprintSources: [{ id: "p1", text: "A page." }], questions: [] };
    expect((await POST(post({ platformToken: await mintToken(), launch: padded }))).status).toBe(200);
    expect(Object.keys(state.lastHandoff!.launch).sort()).toEqual(
      ["contractVersion", "lessonPlanId", "locale", "mode", "preferences", "sessionDuration", "student", "topicId", "topicTitle"],
    );
  });
});

describe("preferences", () => {
  it("defaults preferences to the configured model, echoes them, and dispatches them on the launch", async () => {
    const response = await POST(post({ platformToken: await mintToken(), launch }));
    expect(response.status).toBe(200);
    const body = await response.json();
    expect(body.preferences).toEqual(DEFAULT_PREFERENCES);
    expect(state.lastHandoff?.launch.preferences).toEqual(DEFAULT_PREFERENCES);
  });

  it("reads preferences from the request and puts them on the launch before dispatch", async () => {
    const preferences = {
      llmProvider: LIMITS.enums.llmProvider[0],
      rumikVoice: LIMITS.enums.rumikVoice[5],
    };
    const response = await POST(post({ platformToken: await mintToken(), launch, preferences }));
    expect(response.status).toBe(200);
    expect((await response.json()).preferences).toEqual(preferences);
    expect(state.lastHandoff?.launch.preferences).toEqual(preferences);
  });

  it("strips a stale gender field from a request that predates its removal", async () => {
    const chosen = { llmProvider: LIMITS.enums.llmProvider[0], rumikVoice: LIMITS.enums.rumikVoice[2] };
    const response = await POST(
      post({ platformToken: await mintToken(), launch, preferences: { ...chosen, gender: "female" } }),
    );
    expect(response.status).toBe(200);
    expect((await response.json()).preferences).toEqual(chosen);
    expect(state.lastHandoff?.launch.preferences).toEqual(chosen);
  });

  it("400 when preferences are off the enum lists", async () => {
    const response = await POST(
      post({
        platformToken: await mintToken(),
        launch,
        preferences: { llmProvider: "claude", rumikVoice: LIMITS.enums.rumikVoice[0] },
      }),
    );
    expect(response.status).toBe(400);
    expect((await errorBodyOf(response)).code).toBe("malformed_request");
    // A Sarvam speaker is off the list too.
    const sarvamVoice = await POST(
      post({
        platformToken: await mintToken(),
        launch,
        preferences: { ...DEFAULT_PREFERENCES, rumikVoice: "shruti" },
      }),
    );
    expect(sarvamVoice.status).toBe(400);
  });
});

describe("BP2a section 8 — every status is reachable", () => {
  it("401 when the token is not signed by us", async () => {
    const forged = await mintToken({}, new TextEncoder().encode("some-other-secret-entirely-0000"));
    const response = await POST(post({ platformToken: forged, launch }));
    expect(response.status).toBe(401);
    expect((await errorBodyOf(response)).code).toBe("token_invalid");
  });

  it("401 when the same jti comes back with the same body", async () => {
    const token = await mintToken({ jti: "replayed-jti" });
    expect((await POST(post({ platformToken: token, launch }))).status).toBe(200);
    const response = await POST(post({ platformToken: token, launch }));
    expect(response.status).toBe(401);
    expect((await errorBodyOf(response)).code).toBe("jti_replay");
  });

  it("403 when the role cannot open a tutor session", async () => {
    const response = await POST(
      post({ platformToken: await mintToken({ role: "admin" }), launch }),
    );
    expect(response.status).toBe(403);
    expect((await errorBodyOf(response)).code).toBe("role_not_allowed");
  });

  it("403 when launch.mode disagrees with the claims", async () => {
    const response = await POST(
      post({ platformToken: await mintToken({ mode: "doubt" }), launch }),
    );
    expect(response.status).toBe(403);
    expect((await errorBodyOf(response)).code).toBe("launch_claims_mismatch");
  });

  it("403 when launch.lessonPlanId disagrees with the claims", async () => {
    const response = await POST(
      post({ platformToken: await mintToken({ lessonPlanId: "lp-someone-else" }), launch }),
    );
    expect(response.status).toBe(403);
    expect((await errorBodyOf(response)).code).toBe("launch_claims_mismatch");
  });

  it("403 when the launch is for another learner or another locale", async () => {
    const learner = await POST(
      post({ platformToken: await mintToken({ sub: "somebody-else" }), launch }),
    );
    expect(learner.status).toBe(403);
    expect((await errorBodyOf(learner)).code).toBe("launch_claims_mismatch");
    const locale = await POST(
      post({ platformToken: await mintToken({ locale: LIMITS.enums.locale[1] }), launch }),
    );
    expect(locale.status).toBe(403);
    expect((await errorBodyOf(locale)).code).toBe("launch_claims_mismatch");
  });

  it("409 when the same jti comes back with a DIFFERENT body", async () => {
    const token = await mintToken({ jti: "duplicated-jti" });
    expect((await POST(post({ platformToken: token, launch }))).status).toBe(200);
    const response = await POST(
      post({ platformToken: token, launch: { ...launch, topicTitle: "A different topic" } }),
    );
    expect(response.status).toBe(409);
    expect((await errorBodyOf(response)).code).toBe("duplicate_init_body_mismatch");
  });

  it("413 when the body is over the cap", async () => {
    const oversized = JSON.stringify({ filler: "x".repeat(LIMITS.upload.maxBytes) });
    const response = await POST(post(oversized));
    expect(response.status).toBe(413);
    expect((await errorBodyOf(response)).code).toBe("request_too_large");
  });

  it("429 when the rate-limit seam refuses", async () => {
    state.rateLimitAllows = false;
    const response = await POST(post({ platformToken: await mintToken(), launch }));
    expect(response.status).toBe(429);
    expect((await errorBodyOf(response)).code).toBe("rate_limited");
  });

  it("503 when LiveKit is unreachable", async () => {
    state.livekitThrows = true;
    const response = await POST(post({ platformToken: await mintToken(), launch }));
    expect(response.status).toBe(503);
    expect((await errorBodyOf(response)).code).toBe("livekit_unavailable");
  });

  it("503 — not 401 — when the replay cache is unreachable", async () => {
    state.jtiThrows = true;
    const response = await POST(post({ platformToken: await mintToken(), launch }));
    expect(response.status).toBe(503);
    expect((await errorBodyOf(response)).code).toBe("replay_store_unavailable");
  });

  it("400 when the body is not a launch at all", async () => {
    const response = await POST(post({ nonsense: true }));
    expect(response.status).toBe(400);
    expect((await errorBodyOf(response)).code).toBe("malformed_request");
    const unparseable = await POST(post("{not json"));
    expect(unparseable.status).toBe(400);
  });
});

describe("no error body leaks internals", () => {
  it("never returns an exception message", async () => {
    state.livekitThrows = true;
    const body = await errorBodyOf(await POST(post({ platformToken: await mintToken(), launch })));
    expect(body.message).not.toContain("ECONNREFUSED");
    expect(body.message).not.toContain("127.0.0.1");
    expect(Object.keys(body).sort()).toEqual(["code", "message"]);
  });
});
