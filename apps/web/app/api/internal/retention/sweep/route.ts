import { NextResponse } from "next/server";

import { ServiceError, serviceFailure } from "@/lib/lessons/http";
import { workerAuthorized } from "@/lib/lessons/publisherAuth";
import { sweepExpired } from "@/lib/privacy/erase";

export const runtime = "nodejs";

/**
 * The retention sweep, one batch: erase sessions older than `LIMITS.privacy.retentionDays`
 * and delete checkpoint receipts older than
 * `LIMITS.materials.checkpoint.idempotencyRetentionSeconds`. Called from inside the
 * deployment with the shared worker secret, once a day; the caller repeats while
 * `remaining` is true.
 */
export async function POST(request: Request) {
  try {
    if (!workerAuthorized(request)) throw new ServiceError("worker_unauthorized", 401);
    const swept = await sweepExpired();
    if (swept.erased || swept.receipts)
      console.info(
        `[privacy] retention sweep erased=${swept.erased} receipts=${swept.receipts} remaining=${swept.remaining}`,
      );
    return NextResponse.json(swept, { headers: { "Cache-Control": "no-store" } });
  } catch (error) {
    return serviceFailure(error);
  }
}
