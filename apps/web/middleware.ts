/**
 * CORS for /api/*, locked to one exact origin (W2-T02, P-R03, BP2a section 2.2).
 *
 * There was no CORS layer in this app before this file. That matters in both
 * directions: TCY's launch is a cross-origin `POST` with
 * `Content-Type: application/json`, which is not a CORS-simple request, so the
 * browser ALWAYS sends an `OPTIONS` preflight first — and a Route Handler that
 * exports only `POST` gets Next's automatic OPTIONS reply, which carries `Allow`
 * and no `Access-Control-Allow-*` header at all. The launch would fail before
 * the handler ever ran, with a browser console message that names nothing.
 *
 * WHY MIDDLEWARE AND NOT A PER-ROUTE HELPER:
 *   - the automatic OPTIONS above would have to be hand-overridden in every
 *     route file;
 *   - Next's own route docs say to use Middleware for CORS across handlers;
 *   - a new route (W2-T10's uploads, W2-T12's asset reads) would otherwise ship
 *     with no CORS and nobody would find out until a phone demo;
 *   - the headers have to ride on the 401/403/409/413/429/503 replies too, or
 *     the browser hides the body and TCY sees an opaque network error.
 *
 * WHAT THIS DOES THAT THE OFFICIAL NEXT EXAMPLE DOES NOT: the example merely
 * omits `Access-Control-Allow-Origin` for an unknown origin and still runs the
 * handler, so only a browser is inconvenienced — curl, a script and a
 * compromised server sail straight through. W2-T02's bar is "a request from an
 * unlisted origin is refused", so an unlisted origin gets a typed 403 and the
 * handler never runs.
 */
import { NextResponse, type NextRequest } from "next/server";
import { sessionErrorBody, sessionErrorStatus } from "@tutor/contracts";
import { serverEnv } from "@/lib/config";
import { demoAccessDenied, demoAccessEnabled, hasDemoAccess } from "@/lib/dev/demoAccess";

/**
 * Preflight cache lifetime, seconds.
 *
 * Not in limits.json today: this lane does not own that file, and inventing a
 * `cors` section from a neighbouring lane is how two half-sections get merged.
 * It belongs there — AGENTS.md says every threshold does — and moving it is
 * listed as a needed join for the week's integration pass.
 */
const PREFLIGHT_MAX_AGE_SECONDS = 600;

/**
 * `GET` is listed alongside `POST` because the board reads uploaded assets back
 * over GET (W2-T12) and /api/healthz is a GET. `Access-Control-Allow-Credentials`
 * is deliberately absent: the platform token travels in the JSON body (BP2a
 * section 2.2), no cookie is involved, and enabling credentials would widen the
 * surface and foreclose every later relaxation for nothing.
 */
function applyCorsHeaders(headers: Headers, allowedOrigin: string): void {
  // Emit the CONFIGURED value, never the request's own `Origin`. They are equal
  // by construction here, and echoing the request header is exactly how a
  // reflective-CORS hole gets written the first time someone loosens the check.
  headers.set("Access-Control-Allow-Origin", allowedOrigin);
  headers.set("Access-Control-Allow-Methods", "GET, POST, OPTIONS");
  headers.set("Access-Control-Allow-Headers", "Content-Type");
  headers.set("Access-Control-Max-Age", String(PREFLIGHT_MAX_AGE_SECONDS));
  // Mandatory once the header is conditional: without it a CDN, Next's own
  // cache or TCY's proxy can hand a response minted for one origin to another.
  headers.set("Vary", "Origin");
}

export function middleware(request: NextRequest): Response {
  const pathname = new URL(request.url).pathname;
  const demoSurface = !pathname.startsWith("/api/") || pathname.startsWith("/api/dev/");
  if (demoAccessEnabled() && demoSurface && !hasDemoAccess(request)) return demoAccessDenied();
  if (!pathname.startsWith("/api/")) return NextResponse.next();
  const origin = request.headers.get("origin");
  const allowedOrigin = serverEnv.PLATFORM_ALLOWED_ORIGIN;
  // The tutor's own review/upload UI uses bearer or HttpOnly session authentication.
  if (origin === new URL(request.url).origin) return NextResponse.next();

  // No `Origin` header means this is not a CORS request at all: server-to-server
  // calls, curl, health probes and same-origin navigations. Refusing those would
  // break /api/healthz and the worker's internal callbacks while protecting nothing.
  if (origin === null) {
    return NextResponse.next();
  }

  // EXACT string equality on the full serialized origin — scheme, host and port.
  // Never `endsWith` (which accepts https://tcyonline.com.attacker.io), never
  // `includes` (which accepts https://evil-tcyonline.com), never a regex, and
  // never `*`. `.architecture_blueprint/2_nextjs_livekit_bridge.md` still shows
  // a `?? "*"` default; that RFC line is stale against P-R03.
  if (origin !== allowedOrigin) {
    const body = sessionErrorBody("origin_not_allowed", "this origin may not call the tutor API");
    // No Access-Control-Allow-Origin on this response, on purpose: the refusal
    // must not itself hand out a grant.
    return NextResponse.json(body, {
      status: sessionErrorStatus("origin_not_allowed"),
      headers: { Vary: "Origin" },
    });
  }

  if (request.method === "OPTIONS") {
    // Answered here and returned directly. It must not fall through to the
    // Route Handler — see the note at the top about Next's automatic OPTIONS.
    const preflight = new NextResponse(null, { status: 204 });
    applyCorsHeaders(preflight.headers, allowedOrigin);
    return preflight;
  }

  const response = NextResponse.next();
  applyCorsHeaders(response.headers, allowedOrigin);
  return response;
}

/**
 * `matcher` values must be static literals — Next statically analyses them at
 * build time and silently ignores anything computed. All pages and API routes
 * are covered so an explicitly enabled team demo also protects its pages.
 * Static framework assets remain cacheable. CORS still applies only to APIs.
 *
 * `runtime: "nodejs"` is load-bearing, not a preference. Middleware defaults to
 * the Edge runtime; this file reads `serverEnv`, which imports `@/lib/env`,
 * which imports `node:fs` at module scope. On Edge that fails the build. The
 * Node.js middleware runtime is stable as of Next 15.5 (installed: 15.5.23).
 * The alternative — reading `process.env` directly here — would break the
 * single-reader invariant lib/config.ts declares complete, so it is not an
 * alternative.
 */
export const config = {
  matcher: ["/((?!_next/static|_next/image|favicon.ico).*)"],
  runtime: "nodejs",
};
