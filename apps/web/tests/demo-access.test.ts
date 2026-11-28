import { createHash } from "node:crypto";
import { beforeEach, describe, expect, it, vi } from "vitest";

const config = vi.hoisted(() => ({ TCY_DEMO_PASSWORD_SHA256: undefined as string | undefined }));
vi.mock("@/lib/config", () => ({ serverEnv: config }));
import { demoAccessEnabled, hasDemoAccess } from "@/lib/dev/demoAccess";

function request(credentials?: string) {
  return new Request("https://demo.example/api/dev/lesson-plan", {
    headers: credentials ? { authorization: `Basic ${Buffer.from(credentials).toString("base64")}` } : {},
  });
}

describe("hosted demo access", () => {
  beforeEach(() => { config.TCY_DEMO_PASSWORD_SHA256 = undefined; });
  it("fails closed without an explicit deployment credential", () => {
    expect(demoAccessEnabled()).toBe(false);
    expect(hasDemoAccess(request("team:example"))).toBe(false);
  });
  it("requires the correct username and password on every request", () => {
    config.TCY_DEMO_PASSWORD_SHA256 = createHash("sha256").update("example:password").digest("hex");
    expect(hasDemoAccess(request())).toBe(false);
    expect(hasDemoAccess(request("team:wrong"))).toBe(false);
    expect(hasDemoAccess(request("other:example:password"))).toBe(false);
    expect(hasDemoAccess(request("team:example:password"))).toBe(true);
  });
  it("rejects malformed configured digests", () => {
    config.TCY_DEMO_PASSWORD_SHA256 = "not-a-digest";
    expect(hasDemoAccess(request("team:example"))).toBe(false);
  });
});
