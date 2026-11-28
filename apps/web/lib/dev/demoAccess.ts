import { createHash, timingSafeEqual } from "node:crypto";
import { serverEnv } from "@/lib/config";

/** An explicit deployment opt-in, independent of NODE_ENV and provider mode. */
export function demoAccessEnabled(): boolean {
  return Boolean(serverEnv.TCY_DEMO_PASSWORD_SHA256);
}

export function hasDemoAccess(request: Request): boolean {
  const expected = serverEnv.TCY_DEMO_PASSWORD_SHA256;
  const authorization = request.headers.get("authorization");
  if (!expected || !authorization?.startsWith("Basic ")) return false;
  const decoded = Buffer.from(authorization.slice("Basic ".length), "base64").toString("utf8");
  const separator = decoded.indexOf(":");
  if (separator < 0 || decoded.slice(0, separator) !== "team") return false;
  const actual = createHash("sha256").update(decoded.slice(separator + 1)).digest();
  const expectedBytes = Buffer.from(expected, "hex");
  return actual.length === expectedBytes.length && timingSafeEqual(actual, expectedBytes);
}

export function demoAccessDenied(): Response {
  return new Response("Team demo authentication required", {
    status: 401,
    headers: {
      "WWW-Authenticate": 'Basic realm="Shiftora Tutor demo", charset="UTF-8"',
      "Cache-Control": "no-store",
    },
  });
}
