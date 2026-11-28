import { NextResponse } from "next/server";

import { adminClaims } from "@/lib/auth/adminToken";
import { ServiceError, serviceFailure } from "@/lib/lessons/http";
import { eraseStudent } from "@/lib/privacy/erase";

export const runtime = "nodejs";

/** A learner id is a short opaque string TCY chose; it is only ever a query parameter. */
const MAX_STUDENT_ID_CHARS = 255;

/**
 * Erase every session of one learner in the administrator's tenant. A lesson that is still
 * running is left and counted: call again once it has ended.
 */
export async function DELETE(request: Request, context: { params: Promise<{ studentId: string }> }) {
  try {
    const { studentId } = await context.params;
    if (!studentId || studentId.length > MAX_STUDENT_ID_CHARS) throw new ServiceError("invalid_request", 400);
    const claims = await adminClaims(request, { once: `erase-student:${studentId}` });
    const counts = await eraseStudent(claims.org, studentId);
    console.info(
      `[privacy] learner erased tenant=${claims.org} sessions=${counts.erased} inProgress=${counts.inProgress} by=${claims.sub}`,
    );
    return NextResponse.json(counts, { headers: { "Cache-Control": "no-store" } });
  } catch (error) {
    return serviceFailure(error);
  }
}
