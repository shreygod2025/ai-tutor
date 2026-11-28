import { NextResponse } from "next/server";
import { z } from "zod";
import { LIMITS } from "@tutor/contracts";
import { workerAuthorized } from "@/lib/lessons/publisherAuth";
import { ServiceError, serviceFailure, readJsonBody } from "@/lib/lessons/http";
import { changeCheckpoint, readCheckpoint } from "@/lib/db/checkpoints";

const Operation = z
  .object({
    tenantId: z.string().min(1),
    workerId: z.string().min(1),
    operationId: z.string().uuid(),
    expectedRevision: z.number().int().nonnegative(),
    leaseGeneration: z.number().int().nonnegative().optional(),
    operation: z.enum(LIMITS.enums.checkpointOperation),
    checkpoint: z.record(z.unknown()).optional(),
  })
  .strict();
type Context = { params: Promise<{ sessionId: string }> };
export async function GET(request: Request, context: Context) {
  try {
    if (!workerAuthorized(request)) throw new ServiceError("worker_unauthorized", 401);
    const { sessionId } = await context.params;
    const tenantId = new URL(request.url).searchParams.get("tenantId");
    if (!z.string().uuid().safeParse(sessionId).success || !tenantId)
      throw new ServiceError("malformed_request", 400);
    return NextResponse.json(await readCheckpoint(sessionId, tenantId), {
      headers: { "Cache-Control": "no-store" },
    });
  } catch (error) {
    return serviceFailure(error);
  }
}
export async function POST(request: Request, context: Context) {
  try {
    if (!workerAuthorized(request)) throw new ServiceError("worker_unauthorized", 401);
    const { sessionId } = await context.params;
    const raw = await readJsonBody(request);
    if (Buffer.byteLength(JSON.stringify(raw)) > LIMITS.materials.checkpoint.maxPayloadBytes)
      throw new ServiceError("request_too_large", 413);
    const input = Operation.safeParse(raw);
    if (!z.string().uuid().safeParse(sessionId).success || !input.success)
      throw new ServiceError("malformed_request", 400);
    return NextResponse.json(await changeCheckpoint(sessionId, input.data), {
      headers: { "Cache-Control": "no-store" },
    });
  } catch (error) {
    return serviceFailure(error);
  }
}
