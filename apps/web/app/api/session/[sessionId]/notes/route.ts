import { NextResponse } from "next/server";

import { readSessionAccess } from "@/lib/auth/sessionAccess";
import { serviceFailure } from "@/lib/lessons/http";
import { notesPdfForSession, pdfResponse } from "@/lib/notes/notesForSession";

export const runtime = "nodejs";

/**
 * The learner's notes for this session as a PDF: the lesson they had, as a study sheet
 * built from the plan and their own answers. Requires the session cookie; works during
 * the lesson, with what has been taught so far, and after it. Answer keys appear only
 * for questions the lesson asked.
 */
export async function GET(_request: Request, context: { params: Promise<{ sessionId: string }> }) {
  const { sessionId } = await context.params;
  const access = await readSessionAccess();
  if (!access || access.sessionId !== sessionId) {
    return NextResponse.json({ code: "unauthorized" }, { status: 401, headers: { "Cache-Control": "no-store" } });
  }
  try {
    const pdf = await notesPdfForSession({ sessionId, tenantId: access.tenantId, studentId: access.studentId });
    return pdfResponse(pdf);
  } catch (error) {
    return serviceFailure(error);
  }
}
