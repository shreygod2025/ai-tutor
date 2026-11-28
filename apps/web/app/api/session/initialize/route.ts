/**
 * `POST /api/session/initialize` — the public session launch surface.
 *
 * The implementation lives in `lib/session/initializeSession.ts`: a route module
 * may export only its handlers, and the three server-side lesson brokers import
 * the function directly. See that file for why the split exists.
 */
import { initializeSession } from "@/lib/session/initializeSession";

/** The public HTTP surface. It never carries local preferences. */
export async function POST(request: Request) {
  return initializeSession(request);
}
