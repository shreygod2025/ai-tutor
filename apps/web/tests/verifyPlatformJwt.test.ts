import { afterAll, describe, expect, it, vi } from "vitest";
import {
  createLocalJWKSet,
  errors as JoseErrors,
  exportJWK,
  generateKeyPair,
  SignJWT,
  type JWTVerifyGetKey,
} from "jose";

import { LIMITS } from "@tutor/contracts";
import { AuthError, verifyPlatformJwt } from "@/lib/auth/verifyPlatformJwt";
import { bodyDigest, type AtomicJtiStore } from "@/lib/auth/jtiReplayStore";

/**
 * Stubbed before the first `serverEnv` property read — after the imports, before
 * any call — so `serverEnv` caches this view; restored when the file is done.
 *
 * `PLATFORM_JWT_JWKS_URL` is cleared explicitly: these tests must exercise the
 * two branches by choosing them, not by inheriting whatever the shell's
 * environment happens to hold.
 */
vi.stubEnv("PLATFORM_JWT_HS_SECRET", "local-hs-secret-for-tests-only-0123456789-0123456789-0123456789-abcd");
vi.stubEnv("PLATFORM_JWT_ISSUER", "https://tcy.test");
vi.stubEnv("PLATFORM_JWT_AUDIENCE", "ai-language-tutor");
vi.stubEnv("PLATFORM_JWT_JWKS_URL", undefined);
afterAll(() => vi.unstubAllEnvs());

type JtiStore = AtomicJtiStore;

const DIGEST = bodyDigest('{"launch":"a"}');
const HS_SECRET = new TextEncoder().encode(process.env.PLATFORM_JWT_HS_SECRET);

function freshStore(): JtiStore {
  const keys = new Map<string, string>();
  return {
    async set(key, value) {
      if (keys.has(key)) {
        return null;
      }
      keys.set(key, value);
      return "OK";
    },
    async get(key) {
      return keys.get(key) ?? null;
    },
  };
}

type ClaimOverrides = {
  aud?: string;
  iss?: string;
  ttlSeconds?: number;
  iatOffset?: number;
  role?: string;
  jti?: string;
};

function claimsFor(overrides: ClaimOverrides) {
  return {
    sub: "tcy-user-local",
    sid: "tcy-sid-local",
    org: "tcy-local",
    role: overrides.role ?? "student",
    mode: "teach",
    lessonPlanId: "lp-1",
    locale: "en",
  };
}

async function mintHs(overrides: ClaimOverrides = {}, alg = "HS256"): Promise<string> {
  const now = Math.floor(Date.now() / 1000) + (overrides.iatOffset ?? 0);
  return new SignJWT(claimsFor(overrides))
    .setProtectedHeader({ alg })
    .setIssuer(overrides.iss ?? "https://tcy.test")
    .setAudience(overrides.aud ?? "ai-language-tutor")
    .setIssuedAt(now)
    .setExpirationTime(now + (overrides.ttlSeconds ?? LIMITS.jwt.maxTtlSeconds))
    .setJti(overrides.jti ?? crypto.randomUUID())
    .sign(HS_SECRET);
}

it("readiness verification does not consume the student launch nonce",async()=>{
  const token=await mintHs();const store=freshStore();
  await verifyPlatformJwt(token,{bodyDigest:DIGEST,jtiStore:store,claimReplay:false});
  await verifyPlatformJwt(token,{bodyDigest:DIGEST,jtiStore:store,claimReplay:false});
  await expect(verifyPlatformJwt(token,{bodyDigest:DIGEST,jtiStore:store})).resolves.toBeDefined();
  await expect(verifyPlatformJwt(token,{bodyDigest:DIGEST,jtiStore:store})).rejects.toMatchObject({code:"JTI_REPLAY"});
});

/**
 * The staging key, offline. `generateKeyPair` + `exportJWK` + `createLocalJWKSet`
 * are jose's own hooks for exactly this: the resolver has the same shape the
 * remote one does, so the branch under test is the real branch and no test needs
 * a network or a stubbed fetch.
 */
const staging = await generateKeyPair("RS256", { extractable: true });
const stagingJwks = createLocalJWKSet({ keys: [await exportJWK(staging.publicKey)] });

async function mintRs(overrides: ClaimOverrides = {}): Promise<string> {
  const now = Math.floor(Date.now() / 1000);
  return new SignJWT(claimsFor(overrides))
    .setProtectedHeader({ alg: "RS256" })
    .setIssuer(overrides.iss ?? "https://tcy.test")
    .setAudience(overrides.aud ?? "ai-language-tutor")
    .setIssuedAt(now)
    .setExpirationTime(now + LIMITS.jwt.maxTtlSeconds)
    .setJti(overrides.jti ?? crypto.randomUUID())
    .sign(staging.privateKey);
}

async function codeOf(promise: Promise<unknown>): Promise<string> {
  try {
    await promise;
  } catch (err) {
    return err instanceof AuthError ? err.code : `unexpected:${String(err)}`;
  }
  return "resolved";
}

describe("W2-T01 JWKS branch", () => {
  it("verifies a token signed by the staging key", async () => {
    const claims = await verifyPlatformJwt(await mintRs(), {
      bodyDigest: DIGEST,
      jtiStore: freshStore(),
      keyResolver: stagingJwks,
    });
    expect(claims.org).toBe("tcy-local");
    expect(claims.aud).toBe("ai-language-tutor");
  });

  it("rejects a staging-key token with the wrong aud", async () => {
    expect(
      await codeOf(
        verifyPlatformJwt(await mintRs({ aud: "some-other-app" }), {
          bodyDigest: DIGEST,
          jtiStore: freshStore(),
          keyResolver: stagingJwks,
        }),
      ),
    ).toBe("INVALID_TOKEN");
  });

  it("rejects a staging-key token from the wrong issuer", async () => {
    expect(
      await codeOf(
        verifyPlatformJwt(await mintRs({ iss: "https://not-tcy.test" }), {
          bodyDigest: DIGEST,
          jtiStore: freshStore(),
          keyResolver: stagingJwks,
        }),
      ),
    ).toBe("INVALID_TOKEN");
  });

  it("reports an unreachable key set as infrastructure, not as a bad token", async () => {
    // A JWKS endpoint timeout and a non-200 both mean "we cannot reach TCY",
    // and both used to come back as 401 invalid_token, which sends the on-call
    // to the wrong system.
    const timingOut: JWTVerifyGetKey = async () => {
      throw new JoseErrors.JWKSTimeout();
    };
    const refused: JWTVerifyGetKey = async () => {
      throw new TypeError("fetch failed");
    };
    const token = await mintRs();
    expect(
      await codeOf(
        verifyPlatformJwt(token, {
          bodyDigest: DIGEST,
          jtiStore: freshStore(),
          keyResolver: timingOut,
        }),
      ),
    ).toBe("JWKS_UNAVAILABLE");
    expect(
      await codeOf(
        verifyPlatformJwt(token, {
          bodyDigest: DIGEST,
          jtiStore: freshStore(),
          keyResolver: refused,
        }),
      ),
    ).toBe("JWKS_UNAVAILABLE");
  });

  it("still calls a token signed by an unknown key a bad token", async () => {
    const other = await generateKeyPair("RS256", { extractable: true });
    const otherJwks = createLocalJWKSet({ keys: [await exportJWK(other.publicKey)] });
    expect(
      await codeOf(
        verifyPlatformJwt(await mintRs(), {
          bodyDigest: DIGEST,
          jtiStore: freshStore(),
          keyResolver: otherJwks,
        }),
      ),
    ).toBe("INVALID_TOKEN");
  });
});

describe("HS256 fallback branch", () => {
  it("verifies a locally signed token", async () => {
    const claims = await verifyPlatformJwt(await mintHs(), {
      bodyDigest: DIGEST,
      jtiStore: freshStore(),
    });
    expect(claims.sub).toBe("tcy-user-local");
  });

  it("rejects a wrong-aud token", async () => {
    expect(
      await codeOf(
        verifyPlatformJwt(await mintHs({ aud: "some-other-app" }), {
          bodyDigest: DIGEST,
          jtiStore: freshStore(),
        }),
      ),
    ).toBe("INVALID_TOKEN");
  });

  it("rejects an algorithm outside the allowlist", async () => {
    // Without an explicit `algorithms` option jose accepts every algorithm the
    // key material supports, so an HS384 token would pass on the same secret.
    expect(
      await codeOf(
        verifyPlatformJwt(await mintHs({}, "HS384"), {
          bodyDigest: DIGEST,
          jtiStore: freshStore(),
        }),
      ),
    ).toBe("INVALID_TOKEN");
  });

  it("rejects a token whose declared TTL exceeds the cap", async () => {
    expect(
      await codeOf(
        verifyPlatformJwt(await mintHs({ ttlSeconds: LIMITS.jwt.maxTtlSeconds + 1 }), {
          bodyDigest: DIGEST,
          jtiStore: freshStore(),
        }),
      ),
    ).toBe("CLAIM_MISMATCH");
  });

  it("rejects an expired token as expired", async () => {
    const stale = await mintHs({
      iatOffset: -(LIMITS.jwt.maxTtlSeconds + LIMITS.jwt.clockToleranceSeconds + 60),
    });
    expect(
      await codeOf(verifyPlatformJwt(stale, { bodyDigest: DIGEST, jtiStore: freshStore() })),
    ).toBe("EXPIRED");
  });
});

describe("replay and duplicate handling stay last in the order", () => {
  it("refuses the second use of a jti", async () => {
    const store = freshStore();
    const token = await mintHs({ jti: "fixed-jti-1" });
    await verifyPlatformJwt(token, { bodyDigest: DIGEST, jtiStore: store });
    expect(await codeOf(verifyPlatformJwt(token, { bodyDigest: DIGEST, jtiStore: store }))).toBe(
      "JTI_REPLAY",
    );
  });

  it("calls the same jti with a different body a duplicate init", async () => {
    const store = freshStore();
    const token = await mintHs({ jti: "fixed-jti-2" });
    await verifyPlatformJwt(token, { bodyDigest: DIGEST, jtiStore: store });
    expect(
      await codeOf(
        verifyPlatformJwt(token, { bodyDigest: bodyDigest('{"launch":"b"}'), jtiStore: store }),
      ),
    ).toBe("DUPLICATE_INIT");
  });

  it("does not claim a jti when the signature does not verify", async () => {
    // The whole reason claimJti runs last: a forged token must not be able to
    // burn a legitimate jti inside its window.
    const claimed: string[] = [];
    const watching: JtiStore = {
      async set(key, value) {
        claimed.push(key);
        void value;
        return "OK";
      },
      async get() {
        return null;
      },
    };
    const forged = await new SignJWT(claimsFor({}))
      .setProtectedHeader({ alg: "HS256" })
      .setIssuer("https://tcy.test")
      .setAudience("ai-language-tutor")
      .setIssuedAt()
      .setExpirationTime("2m")
      .setJti("victim-jti")
      .sign(new TextEncoder().encode("a-completely-different-secret-value-here"));
    expect(await codeOf(verifyPlatformJwt(forged, { bodyDigest: DIGEST, jtiStore: watching }))).toBe(
      "INVALID_TOKEN",
    );
    expect(claimed).toEqual([]);
  });

  it("says the replay cache is down rather than blaming the token", async () => {
    const broken: JtiStore = {
      async set() {
        throw new Error("ECONNREFUSED");
      },
      async get() {
        throw new Error("ECONNREFUSED");
      },
    };
    expect(await codeOf(verifyPlatformJwt(await mintHs(), { bodyDigest: DIGEST, jtiStore: broken })))
      .toBe("REPLAY_STORE_UNAVAILABLE");
  });
});
