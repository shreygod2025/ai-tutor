import { afterAll, describe, expect, it, vi } from "vitest";
import { NextRequest } from "next/server";
import { unstable_doesMiddlewareMatch } from "next/experimental/testing/server";

/** Set before the first `serverEnv` read; see verifyPlatformJwt.test.ts. */
const ALLOWED = "https://tutor.tcyonline.com";
vi.stubEnv("PLATFORM_ALLOWED_ORIGIN", ALLOWED);
afterAll(() => vi.unstubAllEnvs());

const { config, middleware } = await import("@/middleware");

const INIT_URL = "https://tutor.example.test/api/session/initialize";

function request(method: string, origin: string | null): NextRequest {
  const headers = new Headers({ "content-type": "application/json" });
  if (origin !== null) {
    headers.set("origin", origin);
  }
  return new NextRequest(INIT_URL, { method, headers });
}

describe("W2-T02 CORS is locked to one exact origin", () => {
  it("refuses a request from an unlisted origin", async () => {
    const response = middleware(request("POST", "https://not-tcy.example.com"));
    expect(response.status).toBe(403);
    expect(response.headers.get("access-control-allow-origin")).toBeNull();
    await expect(response.json()).resolves.toMatchObject({ code: "origin_not_allowed" });
  });

  it("refuses the PREFLIGHT from an unlisted origin too", () => {
    // Refusing only the real request would still let a browser cache a
    // successful preflight and would let a non-browser client through.
    const response = middleware(request("OPTIONS", "https://not-tcy.example.com"));
    expect(response.status).toBe(403);
    expect(response.headers.get("access-control-allow-origin")).toBeNull();
  });

  it.each([
    // suffix match would accept this
    `${ALLOWED}.attacker.io`,
    // prefix / substring match would accept these
    "https://evil-tutor.tcyonline.com",
    "https://tutor.tcyonline.com.evil.io",
    // scheme and port are part of an origin
    "http://tutor.tcyonline.com",
    `${ALLOWED}:8443`,
  ])("refuses the near-miss origin %s", (origin) => {
    expect(middleware(request("POST", origin)).status).toBe(403);
  });

  it("answers the preflight for the configured origin", () => {
    // A cross-origin POST with Content-Type: application/json is never a
    // CORS-simple request, so TCY's launch always preflights, and the preflight
    // must never fall through to the Route Handler.
    const response = middleware(request("OPTIONS", ALLOWED));
    expect(response.status).toBe(204);
    expect(response.headers.get("access-control-allow-origin")).toBe(ALLOWED);
    expect(response.headers.get("access-control-allow-methods")).toContain("POST");
    expect(response.headers.get("access-control-allow-headers")).toBe("Content-Type");
    expect(response.headers.get("access-control-max-age")).toBeTruthy();
    expect(response.headers.get("vary")).toBe("Origin");
    // No cookie is involved: the platform token travels in the JSON body.
    expect(response.headers.get("access-control-allow-credentials")).toBeNull();
  });

  it("blesses the real request from the configured origin", () => {
    const response = middleware(request("POST", ALLOWED));
    expect(response.headers.get("access-control-allow-origin")).toBe(ALLOWED);
    expect(response.headers.get("vary")).toBe("Origin");
    // NextResponse.next() — the handler still runs.
    expect(response.status).toBe(200);
  });

  it("leaves a request with no Origin header alone", () => {
    // Server-to-server calls, curl and health probes are not CORS requests.
    const response = middleware(request("POST", null));
    expect(response.headers.get("access-control-allow-origin")).toBeNull();
    expect(response.status).toBe(200);
  });

  it("never answers with a wildcard", () => {
    for (const origin of [ALLOWED, "https://elsewhere.example", null]) {
      expect(middleware(request("POST", origin)).headers.get("access-control-allow-origin")).not.toBe(
        "*",
      );
    }
  });

  it("matches every /api route and runs on the Node.js runtime", () => {
    // Matchers must be static literals — Next analyses them at build time and
    // ignores computed ones. The Node runtime is what lets this file read
    // serverEnv, which reaches node:fs through lib/env.ts.
    for (const url of ["/api/session/initialize", "/api/dev/lesson-plan", "/", "/session/example"]) {
      expect(unstable_doesMiddlewareMatch({ config, nextConfig: {}, url })).toBe(true);
    }
    expect(unstable_doesMiddlewareMatch({ config, nextConfig: {}, url: "/_next/static/example.js" })).toBe(false);
    expect(config.runtime).toBe("nodejs");
  });
});
