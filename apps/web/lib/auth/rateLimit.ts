/** Distributed fixed-window launch limit. Redis failure refuses new launches. */
import { createHash } from "node:crypto";
import { LIMITS } from "@tutor/contracts";
import { authRedisClient } from "./jtiReplayStore";

export interface RateLimiter {
  allow(key: string, limitPerMinute: number): Promise<boolean> | boolean;
}
/** Explicit injection seam for deterministic tests only. */
export const allowAllLimiter: RateLimiter = { allow: () => true };
export const redisLimiter: RateLimiter = {
  async allow(key, limitPerMinute) {
    const redis = authRedisClient();
    if (redis.status === "wait") await redis.connect();
    const digest = createHash("sha256").update(key).digest("hex");
    const count = await redis.eval(
      "local n=redis.call('INCR',KEYS[1]); if n==1 then redis.call('EXPIRE',KEYS[1],ARGV[1]) end; return n",
      1, `tutor:init:${digest}`, LIMITS.session.secondsPerMinute,
    );
    return Number(count) <= limitPerMinute;
  },
};
export async function allowSessionInit(key: string, limiter: RateLimiter = redisLimiter): Promise<boolean> {
  return limiter.allow(key, LIMITS.rateLimit.sessionInitPerMinutePerIp);
}
