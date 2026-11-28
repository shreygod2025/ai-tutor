/**
 * Cross-instance, restart-surviving replay protection for the TCY platform JWT
 * (W2-T03, P-R04).
 *
 * The claim is one atomic Redis `SET key digest PX <ttl> NX`. Atomic because two
 * Next.js instances can receive the same launch in the same millisecond, and a
 * read-then-write would let both through. `PX` because `LIMITS.jwt.jtiCacheTtlMs`
 * is milliseconds: writing `EX` with the same number would buy a 34-hour window
 * instead of a two-minute one, and no test would notice.
 *
 * ---------------------------------------------------------------------------
 * REDIS DOWN: FAIL CLOSED. This is the opposite of apps/web/lib/db/sessions.ts,
 * and the difference is the point.
 *
 * That module swallows failures because "a session record is a billing and audit
 * artefact ... not on the path that lets a student talk to a tutor". The replay
 * guard IS on that path: it is the control P-R04 exists to provide. Failing it
 * open would mean that while Redis is unreachable, any token captured from a
 * URL, a proxy log or a shared screen can be replayed on every instance for the
 * remainder of its window — and an attacker who can degrade Redis can *cause*
 * that condition and then replay. A missing billing row is recoverable from
 * LiveKit's records; a replayed launch is not recoverable at all.
 *
 * So this module throws, and apps/web/lib/auth/verifyPlatformJwt.ts turns the
 * throw into AuthError("REPLAY_STORE_UNAVAILABLE") -> 503
 * `replay_store_unavailable`. The posture (refuse) and the label (our cache is
 * down, retry) are separate decisions: telling TCY their token is invalid during
 * our outage sends the on-call in the wrong direction.
 * ---------------------------------------------------------------------------
 */
import { createHash } from "node:crypto";
import Redis from "ioredis";

import { LIMITS } from "@tutor/contracts";

import { serverEnv } from "@/lib/config";

export interface AtomicJtiStore {
  set(key: string, value: string, px: "PX", ttlMs: number, nx: "NX"): Promise<"OK" | null>;
  get(key: string): Promise<string | null>;
}

/**
 * What a claim attempt found.
 *
 * `replay`  — the same jti arrived again carrying the same body. BP2a section 8
 *             calls this a 401.
 * `conflict`— the same jti arrived again carrying a DIFFERENT body. BP2a
 *             section 8 calls this a 409, and it is only distinguishable
 *             because the stored value is the body digest rather than "1".
 */
export type JtiClaimOutcome = "claimed" | "replay" | "conflict";

/**
 * Same reason db/client.ts keeps a module singleton, plus one dev-mode fix:
 * `next dev --turbopack` re-evaluates modules on hot reload, so a plain
 * module-level `let` builds a new client (socket + retry timer) on every edit.
 * Stashing it on globalThis keeps exactly one.
 */
type RedisGlobal = typeof globalThis & { __tutorJtiRedis?: Redis };

/**
 * Timeouts are explicit because the defaults are wrong for this call site.
 * ioredis defaults `connectTimeout` to 10 s, and that 10 s would land on a
 * session launch the first time the host silently drops packets rather than
 * refusing them. 3 s is the figure apps/web/lib/db/client.ts already chose for
 * the analogous Postgres case.
 */
const REDIS_TIMEOUT_MS = 3000;

export function authRedisClient(): Redis {
  const scope = globalThis as RedisGlobal;
  if (!scope.__tutorJtiRedis) {
    const redis = new Redis(serverEnv.REDIS_URL, {
      lazyConnect: true,
      enableOfflineQueue: false,
      maxRetriesPerRequest: 1,
      connectTimeout: REDIS_TIMEOUT_MS,
      commandTimeout: REDIS_TIMEOUT_MS,
    });
    // ioredis emits connection errors silently unless something is listening
    // (README: "so that your application won't crash if you're not listening").
    // Without this listener a Redis outage is invisible in the logs, and the
    // only symptom is 503s with no cause beside them. It is an observability
    // fix, not a stability one — nothing here was crashing.
    redis.on("error", (error) => {
      console.error("[auth] jti replay cache: " + String(error));
    });
    scope.__tutorJtiRedis = redis;
  }
  return scope.__tutorJtiRedis;
}

function replayKey(jti: string): string {
  const digest = createHash("sha256").update(jti).digest("hex");
  return `tutor:jti:${digest}`;
}

/** SHA-256 of the raw request text. Hash the bytes, never a re-serialised object. */
export function bodyDigest(rawBody: string): string {
  return createHash("sha256").update(rawBody).digest("hex");
}

/**
 * Claim `jti` for `LIMITS.jwt.jtiCacheTtlMs`, storing the request-body digest as
 * the value so a duplicate can be told apart from a replay.
 *
 * Throws if the store is unreachable. See the fail-closed note at the top.
 */
export async function claimJti(
  jti: string,
  digest: string,
  store: AtomicJtiStore = authRedisClient(),
): Promise<JtiClaimOutcome> {
  if (store instanceof Redis && store.status === "wait") {
    await store.connect();
  }
  const key = replayKey(jti);
  const result = await store.set(key, digest, "PX", LIMITS.jwt.jtiCacheTtlMs, "NX");
  if (result === "OK") {
    return "claimed";
  }
  // Two calls rather than `SET ... NX GET`: the single-call form needs Redis
  // >= 7.0, Compose pins redis:7-alpine but TCY's VM version is unknown, and the
  // read is safe without atomicity because the value never changes after the
  // first write.
  const stored = await store.get(key);
  return stored !== null && stored !== digest ? "conflict" : "replay";
}
