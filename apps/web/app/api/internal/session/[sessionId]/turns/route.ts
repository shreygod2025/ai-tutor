/**
 * The turn journal's way in: the tutor worker appends a batch of a session's turns
 * (`LIMITS.paths.sessionTurns`). Worker-only, behind the shared secret, as the checkpoint
 * route is; the tenant in the body must own the session. A batch sent again is harmless:
 * a stored key is never written over (`lib/db/turns.ts`).
 */
import { NextResponse } from "next/server";
import { z } from "zod";
import { LIMITS, turnRoleSchema } from "@tutor/contracts";
import { workerAuthorized } from "@/lib/lessons/publisherAuth";
import { ServiceError, serviceFailure, readJsonBody } from "@/lib/lessons/http";
import { appendTurns } from "@/lib/db/turns";

/** The kinds each role's turns come in. */
const KINDS: Record<z.infer<typeof turnRoleSchema>, readonly string[]> = {
  learner: LIMITS.enums.learnerTurnKind,
  tutor: LIMITS.enums.tutorTurnKind,
};

const Label = z.string().min(1).nullable().optional();

const Turn = z
  .object({
    turnId: z.number().int().nonnegative().max(Number.MAX_SAFE_INTEGER),
    seq: z.number().int().nonnegative(),
    at: z.string().datetime({ offset: true }),
    role: turnRoleSchema,
    kind: z.string(),
    // The whole text: no length is imposed beyond the body's own cap.
    text: z.string(),
    heard: z.string().nullable().optional(),
    spoken: z.boolean().nullable().optional(),
    interrupted: z.boolean().nullable().optional(),
    beat: Label,
    targetId: Label,
    stage: Label,
    verdict: Label,
    action: Label,
    latencyMs: z.record(z.number().nonnegative()).nullable().optional(),
  })
  .strict()
  .refine((turn) => KINDS[turn.role].includes(turn.kind), { message: "kind does not fit role" });

const Batch = z
  .object({
    tenantId: z.string().min(1),
    turns: z.array(Turn).min(1).max(LIMITS.session.journal.maxBatchTurns),
  })
  .strict()
  .refine(
    ({ turns }) => new Set(turns.map((turn) => `${turn.turnId}:${turn.seq}`)).size === turns.length,
    { message: "a key appears twice in the batch" },
  );

type Context = { params: Promise<{ sessionId: string }> };

export async function POST(request: Request, context: Context) {
  try {
    if (!workerAuthorized(request)) throw new ServiceError("worker_unauthorized", 401);
    const { sessionId } = await context.params;
    const input = Batch.safeParse(await readJsonBody(request));
    if (!z.string().uuid().safeParse(sessionId).success || !input.success)
      throw new ServiceError("malformed_request", 400);
    return NextResponse.json(await appendTurns(sessionId, input.data.tenantId, input.data.turns), {
      headers: { "Cache-Control": "no-store" },
    });
  } catch (error) {
    return serviceFailure(error);
  }
}
