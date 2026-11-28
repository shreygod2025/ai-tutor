/**
 * Host JWT verification (P-R01, W2-T01).
 *
 * THE ORDER BELOW IS THE CONTROL. docs/operations/security.md "Session init, in order"
 * fixes it, and reordering it is a vulnerability, not a refactor:
 *
 *   1. signature — JWKS in production, HS256 locally
 *   2. `aud` and `iss`                      | one jwtVerify call does 1-3
 *   3. `exp` / `nbf` with the allowed skew  |
 *   4. parse the claims (unparsed claims are not claims)
 *   5. declared TTL against LIMITS.jwt.maxTtlSeconds
 *   6. claim the `jti`
 *
 * Two things are deliberate about this file's shape.
 *
 * The JWKS branch changes exactly ONE argument — the key material — and one
 * option (`algorithms`). It is not a second copy of the function body, because
 * two copies is how the order drifts apart.
 *
 * `claimJti` stays LAST, after the signature is proven. Claiming a jti before
 * verifying the signature would let an unauthenticated attacker POST a forged
 * token carrying a legitimate jti and burn it, denying the real launch for the
 * remainder of its window.
 *
 * The declared TTL check follows claim parsing because jose types exp/iat as
 * possibly undefined. Expiry/not-before remain checked inside jwtVerify.
 * Key selection is deployment-configured: NODE_ENV itself does not prohibit
 * the HS256 branch. Production JWKS configuration needs deployment validation.
 */
import {
  createRemoteJWKSet,
  jwtVerify,
  errors as JoseErrors,
  type JWTVerifyGetKey,
} from "jose";
import { LIMITS, PlatformJwtClaimsSchema, type PlatformJwtClaims } from "@tutor/contracts";
import { serverEnv } from "@/lib/config";
import { claimJti, type AtomicJtiStore } from "@/lib/auth/jtiReplayStore";

export class AuthError extends Error {
  readonly code:
    | "INVALID_TOKEN"
    | "EXPIRED"
    | "CLAIM_MISMATCH"
    | "CONFIG"
    | "JTI_REPLAY"
    /** Same jti, different request body — BP2a section 8's 409, not a replay. */
    | "DUPLICATE_INIT"
    /** TCY's key set is unreachable. Their token may be perfectly good. */
    | "JWKS_UNAVAILABLE"
    /** Our replay cache is unreachable. Fail closed; see jtiReplayStore.ts. */
    | "REPLAY_STORE_UNAVAILABLE";

  constructor(code: AuthError["code"], message: string, readonly cause?: unknown) {
    super(message);
    this.code = code;
  }
}

export interface VerifyPlatformJwtOptions {
  /** SHA-256 of the raw request body. Lets a duplicate init be told from a replay. */
  bodyDigest: string;
  /** Test seam, mirroring `claimJti(jti, digest, store)`. Never set in production. */
  jtiStore?: AtomicJtiStore;
  /** Test seam: a key resolver standing in for the remote JWKS. */
  keyResolver?: JWTVerifyGetKey;
  /** Readiness checking verifies the token without consuming a launch nonce. */
  claimReplay?: boolean;
}

/**
 * One resolver per process, not one per request.
 *
 * `createRemoteJWKSet` returns a resolver with its own cache; building it inside
 * the handler would refetch TCY's key set on every launch, adding up to jose's
 * 5 s fetch timeout to the session-init path and flooding their endpoint. The
 * globalThis stash is for `next dev --turbopack`, which re-evaluates modules on
 * hot reload.
 */
type JwksGlobal = typeof globalThis & {
  __tutorPlatformJwks?: { url: string; resolver: JWTVerifyGetKey };
};

function remoteJwks(url: string): JWTVerifyGetKey {
  const scope = globalThis as JwksGlobal;
  if (!scope.__tutorPlatformJwks || scope.__tutorPlatformJwks.url !== url) {
    scope.__tutorPlatformJwks = { url, resolver: createRemoteJWKSet(new URL(url)) };
  }
  return scope.__tutorPlatformJwks.resolver;
}

/**
 * "We cannot reach the key set" is not "your token is bad".
 *
 * jose reports JWKS transport trouble three different ways and only one of them
 * is a recognisable subclass: a non-200 from the endpoint throws the BASE
 * JOSEError (code ERR_JOSE_GENERIC), a timeout throws JWKSTimeout, and a DNS or
 * TLS failure propagates the raw `fetch` rejection, which is not a JOSEError at
 * all. Mapping all three to 401 would turn a TCY outage into a wall of "invalid
 * token" and point the on-call at the wrong system.
 */
function isKeySetUnreachable(err: unknown): boolean {
  if (err instanceof JoseErrors.JWKSTimeout) {
    return true;
  }
  if (err instanceof JoseErrors.JOSEError) {
    return err.code === "ERR_JOSE_GENERIC";
  }
  return true;
}

export async function verifyPlatformJwt(
  token: string,
  options: VerifyPlatformJwtOptions,
): Promise<PlatformJwtClaims> {
  // Env is read only through lib/config.ts (W1-T14). `serverEnv` carries the
  // same defaults these lines used to spell out, and throws if this module is
  // ever pulled into a client bundle. It also imports lib/env, so the repo-root
  // `.env` loader still runs.
  const issuer = serverEnv.PLATFORM_JWT_ISSUER;
  const audience = serverEnv.PLATFORM_JWT_AUDIENCE;
  const jwksUrl = serverEnv.PLATFORM_JWT_JWKS_URL;

  // THE BRANCH IS ON DEPLOYMENT CONFIGURATION, NEVER ON THE TOKEN. Reading
  // `alg` out of the token's own header to decide which key to use is textbook
  // algorithm confusion: the attacker picks the verifier. `algorithms` is set
  // explicitly on both sides because jose otherwise accepts every algorithm the
  // key type supports, which would let an HS384 token through the local branch.
  let key: Uint8Array | JWTVerifyGetKey;
  let algorithms: string[];
  if (options.keyResolver) {
    key = options.keyResolver;
    algorithms = [serverEnv.PLATFORM_JWT_JWKS_ALGORITHM];
  } else if (jwksUrl) {
    key = remoteJwks(jwksUrl);
    algorithms = [serverEnv.PLATFORM_JWT_JWKS_ALGORITHM];
  } else {
    const secret = serverEnv.PLATFORM_JWT_HS_SECRET;
    if (!secret) {
      throw new AuthError("CONFIG", "PLATFORM_JWT_HS_SECRET is not set");
    }
    key = new TextEncoder().encode(secret);
    algorithms = ["HS256"];
  }
  const usingKeySet = Boolean(options.keyResolver || jwksUrl);

  try {
    const { payload } = await jwtVerify(token, key, {
      issuer,
      audience,
      algorithms,
      clockTolerance: LIMITS.jwt.clockToleranceSeconds,
    });
    const parsed = PlatformJwtClaimsSchema.safeParse(payload);
    if (!parsed.success) {
      throw new AuthError("CLAIM_MISMATCH", parsed.error.message);
    }
    const ttl = parsed.data.exp - parsed.data.iat;
    if (ttl <= 0 || ttl > LIMITS.jwt.maxTtlSeconds) {
      throw new AuthError(
        "CLAIM_MISMATCH",
        `JWT TTL exceeds ${LIMITS.jwt.maxTtlSeconds}s`,
      );
    }
    if (options.claimReplay === false) return parsed.data;
    // Fail CLOSED when the replay cache is unreachable, and say which thing is
    // broken. jtiReplayStore.ts carries the full argument.
    let outcome;
    try {
      outcome = await claimJti(parsed.data.jti, options.bodyDigest, options.jtiStore);
    } catch (err) {
      throw new AuthError("REPLAY_STORE_UNAVAILABLE", "replay cache unavailable", err);
    }
    if (outcome === "conflict") {
      throw new AuthError("DUPLICATE_INIT", "jti reused with a different body");
    }
    if (outcome === "replay") {
      throw new AuthError("JTI_REPLAY", "jti already used");
    }
    return parsed.data;
  } catch (err) {
    if (err instanceof AuthError) {
      throw err;
    }
    if (err instanceof JoseErrors.JWTExpired) {
      throw new AuthError("EXPIRED", "platform token expired", err);
    }
    if (usingKeySet && isKeySetUnreachable(err)) {
      throw new AuthError("JWKS_UNAVAILABLE", "platform key set unavailable", err);
    }
    throw new AuthError("INVALID_TOKEN", "platform token invalid", err);
  }
}
