import { adminClaims } from "@/lib/auth/adminToken";
import { ServiceError, serviceFailure } from "@/lib/lessons/http";
import { notesPdfForSession, pdfResponse } from "@/lib/notes/notesForSession";

export const runtime = "nodejs";

const UUID = /^[\da-f]{8}-[\da-f]{4}-[\da-f]{4}-[\da-f]{4}-[\da-f]{12}$/iu;

/**
 * A session's notes for an administrator: the same sheet the learner downloads, for a
 * session in the administrator's own tenant. Read-only; no launch nonce is consumed.
 */
export async function GET(request: Request, context: { params: Promise<{ sessionId: string }> }) {
  try {
    const claims = await adminClaims(request);
    const { sessionId } = await context.params;
    if (!UUID.test(sessionId)) throw new ServiceError("session_not_found", 404);
    const pdf = await notesPdfForSession({ sessionId, tenantId: claims.org });
    return pdfResponse(pdf);
  } catch (error) {
    return serviceFailure(error);
  }
}
