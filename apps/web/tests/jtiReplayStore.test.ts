import { describe, expect, it, vi } from "vitest";

import { LIMITS } from "@tutor/contracts";
import { bodyDigest, claimJti, type AtomicJtiStore } from "@/lib/auth/jtiReplayStore";

/**
 * Stands in for the Redis PROCESS, not for the client: the backing map is passed
 * in, so two client objects — or two module instances — can share one server the
 * way two Next.js instances do. It also asserts the wire form, because `EX`
 * instead of `PX` would silently turn a 125-second nonce window into a 34-hour
 * one and no other assertion in this file would notice.
 */
class SharedFakeRedis implements AtomicJtiStore {
  constructor(private readonly keys: Map<string, string>) {}

  async set(key: string, value: string, px: "PX", ttlMs: number, nx: "NX") {
    expect(px).toBe("PX");
    expect(nx).toBe("NX");
    expect(ttlMs).toBe(LIMITS.jwt.jtiCacheTtlMs);
    if (this.keys.has(key)) {
      return null;
    }
    this.keys.set(key, value);
    return "OK" as const;
  }

  async get(key: string) {
    return this.keys.get(key) ?? null;
  }
}

const digest = bodyDigest('{"launch":"a"}');

describe("Redis jti replay store", () => {
  it("refuses a replay after the application process restarts", async () => {
    // The state Redis is holding. It is the only thing that survives below.
    const redisState = new Map<string, string>();

    expect(await claimJti("same-jti", digest, new SharedFakeRedis(redisState))).toBe("claimed");

    // Discard every module this app has loaded and import the replay store
    // again from scratch. That is what a restart does to process-local state,
    // and it is precisely what the old in-memory guard could not survive
    // (P-R04). Nothing carries over except `redisState`.
    vi.resetModules();
    const restarted = await import("@/lib/auth/jtiReplayStore");
    expect(restarted.claimJti).not.toBe(claimJti);

    expect(await restarted.claimJti("same-jti", digest, new SharedFakeRedis(redisState))).toBe(
      "replay",
    );
  });

  it("refuses a replay through a second application instance", async () => {
    const redisState = new Map<string, string>();
    expect(await claimJti("shared-jti", digest, new SharedFakeRedis(redisState))).toBe("claimed");
    expect(await claimJti("shared-jti", digest, new SharedFakeRedis(redisState))).toBe("replay");
  });

  it("tells a duplicate init apart from a replay by the body digest", async () => {
    const redisState = new Map<string, string>();
    expect(await claimJti("dup-jti", digest, new SharedFakeRedis(redisState))).toBe("claimed");
    // Same token, different body: BP2a section 8's 409, not its 401.
    expect(
      await claimJti("dup-jti", bodyDigest('{"launch":"b"}'), new SharedFakeRedis(redisState)),
    ).toBe("conflict");
  });

  it("fails closed when the store is unreachable", async () => {
    const unreachable: AtomicJtiStore = {
      async set() {
        throw new Error("ECONNREFUSED");
      },
      async get() {
        throw new Error("ECONNREFUSED");
      },
    };
    // It must throw rather than return "claimed". A `catch` that let the launch
    // through would restore unlimited replay of any captured token for as long
    // as Redis is down — and an attacker who can degrade Redis can arrange that.
    await expect(claimJti("unreachable-jti", digest, unreachable)).rejects.toThrow();
  });

  it("keys the cache by digest, never by the raw jti", async () => {
    const redisState = new Map<string, string>();
    await claimJti("secret-jti", digest, new SharedFakeRedis(redisState));
    const [key] = [...redisState.keys()];
    expect(key.startsWith("tutor:jti:")).toBe(true);
    expect(key).not.toContain("secret-jti");
  });
});
