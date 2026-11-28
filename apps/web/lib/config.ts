/**
 * The Next.js app's only door to `process.env`.
 *
 * `lib/env.ts` stays what it is — a loader that pulls the repo-root `.env` into
 * `process.env`, because Next only auto-loads `apps/web/.env*`. This module is
 * the typed, validated accessor on top of it. Route handlers and libraries read
 * `serverEnv` / `publicEnv`; nothing else in `apps/web` should touch
 * `process.env` directly.
 *
 * Two halves, and the split is a security boundary, not a style choice:
 *
 *   serverEnv  — secrets. Throws if it is ever reached from the browser.
 *   publicEnv  — `NEXT_PUBLIC_*` only. Safe to ship in a client bundle.
 *
 * PROVIDER KEYS MUST NEVER REACH THE BROWSER. STT, TTS and LLM credentials are
 * held by the Python worker (`tutor_agent.config`) and by nothing on this side.
 * There is deliberately no field for them below: if you find yourself adding
 * one, the design is wrong — the browser talks to LiveKit with a short-lived
 * room token, and the worker talks to the vendors.
 */
import "@/lib/env";
import { z } from "zod";
import { publicEnv } from "./publicConfig";
import { LIMITS } from "@tutor/contracts";

/** Matches the fallback in mintRoomToken.ts and the port Compose publishes. */
const DEFAULT_LIVEKIT_URL = "ws://127.0.0.1:7880";

/* -------------------------------------------------------------------------- */
/* Server-only                                                                 */
/* -------------------------------------------------------------------------- */

/**
 * Defaults are the ones already living in the call sites, preserved exactly so
 * this module is a drop-in replacement:
 *
 *   apps/web/lib/auth/verifyPlatformJwt.ts — issuer, audience
 *   apps/web/lib/livekit/mintRoomToken.ts  — devkey / secret / ws://127.0.0.1:7880
 *
 * `PLATFORM_JWT_HS_SECRET` intentionally has NO default and is optional here:
 * its call sites throw their own typed error (`AuthError("CONFIG", ...)`) when
 * it is absent, and swallowing that into a Zod parse failure at import time
 * would turn a clean 500 into a module-load crash.
 */
const ServerEnvSchema = z.object({
  /** LiveKit API key. Consumed by mintRoomToken.ts. Must match the worker's LIVEKIT_API_KEY. */
  LIVEKIT_API_KEY: z.string().min(1).default("devkey"),
  /** LiveKit API secret. Consumed by mintRoomToken.ts. Never logged, never serialised. */
  LIVEKIT_API_SECRET: z.string().min(1).default("secret"),
  /** LiveKit ws:// or wss:// URL. Consumed by mintRoomToken.ts and returned to the client. */
  LIVEKIT_URL: z.string().min(1).optional(),
  /** Explicit dispatch name shared with this deployment's worker. */
  LIVEKIT_AGENT_NAME: z.string().min(1).default(LIMITS.livekit.agentName),
  /**
   * HS256 secret for the TCY platform JWT. Local mock only, and the fallback
   * W2-T01 ships: it is used exactly when `PLATFORM_JWT_JWKS_URL` is absent.
   */
  PLATFORM_JWT_HS_SECRET: z.string().min(1).optional(),
  /**
   * TCY's JWKS endpoint. Consumed by verifyPlatformJwt.ts, and the ONLY switch
   * between the two verification branches: set it and tokens are verified
   * against TCY's published keys, leave it unset and the local HS256 secret is
   * used. The branch is never taken from the token's own `alg` header — that is
   * algorithm confusion, and it lets the attacker pick the verifier.
   *
   * BLOCKED: the value is TCY's to supply (ADR-022, open). Nothing here needs
   * to change on the day it lands except this one variable.
   */
  PLATFORM_JWT_JWKS_URL: z.string().url().optional(),
  /**
   * The single algorithm accepted on the JWKS branch. BP2a section 2.1 says
   * "RS256 via JWKS preferred"; confirm with TCY before staging. jose allows
   * every algorithm a key type supports unless this allowlist is passed, so it
   * is not decoration.
   */
  PLATFORM_JWT_JWKS_ALGORITHM: z.string().min(1).default("RS256"),
  /**
   * The exact web origin allowed to call /api/*. Consumed by middleware.ts.
   * Scheme + host + port, compared with string equality — never a suffix, never
   * a regex, and never `*`. BP2a section 2.2 and P-R03.
   *
   * BLOCKED on TCY's exact web address; the local default is the dev origin so
   * `npm run web` keeps working. `.architecture_blueprint/2_nextjs_livekit_bridge.md`
   * defaults this to `"*"` — that RFC line is stale against P-R03, and the
   * refinement below makes copying it a startup failure rather than a silent hole.
   */
  PLATFORM_ALLOWED_ORIGIN: z
    .string()
    .min(1)
    .refine((value) => value !== "*", { message: "PLATFORM_ALLOWED_ORIGIN must be an exact origin" })
    .default("http://localhost:3000"),
  /** Expected `iss`. Consumed by verifyPlatformJwt.ts and the bench upload route. */
  PLATFORM_JWT_ISSUER: z.string().min(1).default("https://tcyonline.com"),
  /** Expected `aud`. Consumed by verifyPlatformJwt.ts. */
  PLATFORM_JWT_AUDIENCE: z.string().min(1).default("ai-language-tutor"),
  /** Postgres DSN. Consumed by the session-record writer (W1-T17). Optional in W1. */
  DATABASE_URL: z.string().min(1).optional(),
  /** Redis DSN. Used for atomic, cross-instance JWT replay protection. */
  REDIS_URL: z.string().min(1).default("redis://127.0.0.1:6379"),
  /** Shared only with the Agents worker for authenticated internal callbacks. */
  WORKER_SHARED_SECRET: z.string().min(1).optional(),
  TCY_DEV_STUDENT_NAME: z.string().trim().min(1).optional(),
  /** Enables password-protected team demo pages and the bench upload route. */
  TCY_DEMO_PASSWORD_SHA256: z.string().min(1).optional(),
  /** Server-side publisher identities for `POST /api/lessons`; only SHA-256 token digests. */
  TCY_MATERIAL_CREDENTIALS: z.string().min(1).optional(),
  /** Hosts a lesson PDF and the files it links may be fetched from, comma-separated. */
  LESSON_ALLOWED_HOSTS: z.string().min(1).optional(),
});

export type ServerEnv = z.infer<typeof ServerEnvSchema> & {
  /** LIVEKIT_URL, falling back to the public var and then the Compose default. */
  readonly livekitUrl: string;
};

function assertServerOnly(): void {
  if (typeof window !== "undefined") {
    throw new Error(
      "serverEnv was read from client code. It holds secrets and must never be " +
        "bundled for the browser. Import publicEnv instead, or move this call " +
        "into a route handler or server component.",
    );
  }
}

let cached: ServerEnv | undefined;

function resolveServerEnv(): ServerEnv {
  if (cached) {
    return cached;
  }
  const parsed = ServerEnvSchema.safeParse({
    LIVEKIT_API_KEY: process.env.LIVEKIT_API_KEY || undefined,
    LIVEKIT_API_SECRET: process.env.LIVEKIT_API_SECRET || undefined,
    LIVEKIT_URL: process.env.LIVEKIT_URL || undefined,
    LIVEKIT_AGENT_NAME: process.env.LIVEKIT_AGENT_NAME || undefined,
    PLATFORM_JWT_HS_SECRET: process.env.PLATFORM_JWT_HS_SECRET || undefined,
    PLATFORM_JWT_JWKS_URL: process.env.PLATFORM_JWT_JWKS_URL || undefined,
    PLATFORM_JWT_JWKS_ALGORITHM: process.env.PLATFORM_JWT_JWKS_ALGORITHM || undefined,
    PLATFORM_ALLOWED_ORIGIN: process.env.PLATFORM_ALLOWED_ORIGIN || undefined,
    PLATFORM_JWT_ISSUER: process.env.PLATFORM_JWT_ISSUER || undefined,
    PLATFORM_JWT_AUDIENCE: process.env.PLATFORM_JWT_AUDIENCE || undefined,
    DATABASE_URL: process.env.DATABASE_URL || undefined,
    REDIS_URL: process.env.REDIS_URL || undefined,
    WORKER_SHARED_SECRET: process.env.WORKER_SHARED_SECRET || undefined,
    TCY_DEV_STUDENT_NAME: process.env.TCY_DEV_STUDENT_NAME || undefined,
    TCY_DEMO_PASSWORD_SHA256: process.env.TCY_DEMO_PASSWORD_SHA256 || undefined,
    TCY_MATERIAL_CREDENTIALS: process.env.TCY_MATERIAL_CREDENTIALS || undefined,
    LESSON_ALLOWED_HOSTS: process.env.LESSON_ALLOWED_HOSTS || undefined,
  });
  if (!parsed.success) {
    throw new Error(`Invalid server environment: ${parsed.error.message}`);
  }
  cached = {
    ...parsed.data,
    livekitUrl: parsed.data.LIVEKIT_URL ?? publicEnv.NEXT_PUBLIC_LIVEKIT_URL ?? DEFAULT_LIVEKIT_URL,
  };
  return cached;
}

/**
 * Validated server-only environment.
 *
 * A Proxy rather than a plain object so the browser guard fires on the first
 * property read wherever this module gets pulled into a client bundle, instead
 * of silently handing back `undefined` and minting a token signed with nothing.
 */
export const serverEnv: ServerEnv = new Proxy({} as ServerEnv, {
  get(_target, prop: string | symbol) {
    assertServerOnly();
    return resolveServerEnv()[prop as keyof ServerEnv];
  },
  has(_target, prop: string | symbol) {
    assertServerOnly();
    return prop in resolveServerEnv();
  },
  ownKeys() {
    assertServerOnly();
    return Reflect.ownKeys(resolveServerEnv());
  },
  getOwnPropertyDescriptor(_target, prop: string | symbol) {
    assertServerOnly();
    return Reflect.getOwnPropertyDescriptor(resolveServerEnv(), prop);
  },
});

/* -------------------------------------------------------------------------- */
/* Public                                                                      */
/* -------------------------------------------------------------------------- */

/**
 * `NEXT_PUBLIC_*` only — everything here is inlined into the client bundle at
 * build time and is world-readable. Adding a secret to this object publishes it.
 *
 * Each var is spelled out as a full `process.env.NEXT_PUBLIC_…` literal because
 * Next's build-time substitution is textual; a computed lookup yields undefined
 * in the browser.
 */
export { publicEnv } from "./publicConfig";

/** The LiveKit URL the browser should dial. Safe on both sides. */
export function livekitUrlForClient(): string {
  return publicEnv.NEXT_PUBLIC_LIVEKIT_URL ?? DEFAULT_LIVEKIT_URL;
}

/* -------------------------------------------------------------------------- */
/* Diagnostics                                                                 */
/* -------------------------------------------------------------------------- */

/**
 * Redacted, log-safe summary. Secrets report `present` / `missing` and never
 * their value — mirrors `Settings.describe()` on the Python side.
 */
export function describeServerEnv(): string {
  assertServerOnly();
  const env = resolveServerEnv();
  const presence = (v: string | undefined) => (v ? "present" : "missing");
  return [
    `livekit_url=${env.livekitUrl}`,
    `livekit_key=${presence(env.LIVEKIT_API_KEY)}`,
    `livekit_secret=${presence(env.LIVEKIT_API_SECRET)}`,
    `jwt_secret=${presence(env.PLATFORM_JWT_HS_SECRET)}`,
    `jwt_jwks=${presence(env.PLATFORM_JWT_JWKS_URL)}`,
    `allowed_origin=${env.PLATFORM_ALLOWED_ORIGIN}`,
    `jwt_issuer=${env.PLATFORM_JWT_ISSUER}`,
    `jwt_audience=${env.PLATFORM_JWT_AUDIENCE}`,
    `database=${presence(env.DATABASE_URL)}`,
    `redis=${presence(env.REDIS_URL)}`,
  ].join(" ");
}

/* -------------------------------------------------------------------------- */
/* INTEGRATION POINT (W2-T01): real TCY JWKS — the code is built, the value is  */
/* missing                                                                      */
/* -------------------------------------------------------------------------- */
/*
 * The branch now exists in apps/web/lib/auth/verifyPlatformJwt.ts: JWKS when
 * `PLATFORM_JWT_JWKS_URL` is set, HS256 otherwise. What plugs in is three
 * values, all TCY's, none of them code:
 *
 *   PLATFORM_JWT_JWKS_URL        TCY's published key set
 *   PLATFORM_JWT_ISSUER          the agreed `iss` (default here is a guess)
 *   PLATFORM_JWT_JWKS_ALGORITHM  confirm RS256 before staging
 *
 * The verification ORDER in docs/operations/security.md does not change — reordering it is
 * a vulnerability, not a refactor. Nothing about this belongs in publicEnv.
 * ADR-022 stays OPEN until the three values land.
 */

/* -------------------------------------------------------------------------- */
/* INTEGRATION POINT (W2-T02): the real TCY origin                             */
/* -------------------------------------------------------------------------- */
/*
 * apps/web/middleware.ts refuses any browser origin that is not exactly
 * `PLATFORM_ALLOWED_ORIGIN`. The mechanism is done and tested; the value is
 * TCY's exact web address and is not known yet, so the default is the local dev
 * origin. Setting it is a one-variable deployment change, not a code change.
 */

/* -------------------------------------------------------------------------- */
/* INTEGRATION POINT (W1-T14): vendor keys are NOT here                        */
/* -------------------------------------------------------------------------- */
/*
 * STT / TTS / LLM credentials live only in the Python worker's
 * workers/agent/src/tutor_agent/config.py. If a task ever seems to need one in
 * apps/web, the answer is a server-side call to the worker, never an env var on
 * this side — .agents/hooks/verify-forbidden.py fails any provider SDK import
 * under apps/web/ for exactly this reason.
 */

/* -------------------------------------------------------------------------- */
/* Adopted by (W1-T23 integration pass)                                        */
/* -------------------------------------------------------------------------- */
/*
 * Every server-side reader of the environment in apps/web now goes through this
 * module. The migration is complete, not planned:
 *
 *   apps/web/lib/auth/verifyPlatformJwt.ts  serverEnv.PLATFORM_JWT_HS_SECRET
 *                                           serverEnv.PLATFORM_JWT_ISSUER
 *                                           serverEnv.PLATFORM_JWT_AUDIENCE
 *   apps/web/lib/livekit/mintRoomToken.ts   serverEnv.LIVEKIT_API_KEY
 *                                           serverEnv.LIVEKIT_API_SECRET
 *                                           serverEnv.livekitUrl
 *   apps/web/app/api/dev/lesson-plan/route.ts  serverEnv.PLATFORM_JWT_HS_SECRET
 *                                           serverEnv.PLATFORM_JWT_ISSUER
 *                                           serverEnv.PLATFORM_JWT_AUDIENCE
 *   apps/web/lib/db/client.ts               serverEnv.DATABASE_URL
 *
 * Every default is byte-identical to the one it replaced. Two remaining
 * `process.env` reads in apps/web are deliberate and correct:
 *
 *   lib/env.ts                    the loader itself — it WRITES process.env
 *   app/api/dev/lesson-plan/route.ts  NODE_ENV, a Next build-time constant that is
 *                                     not configuration and has no default to keep
 *
 * A new server-side variable belongs in ServerEnvSchema above, with a doc
 * comment naming its consumer. A new `process.env` read anywhere else in
 * apps/web is a regression.
 */
