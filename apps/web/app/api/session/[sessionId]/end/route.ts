import { timingSafeEqual } from "node:crypto";
import { NextResponse } from "next/server";
import { z } from "zod";
import { LIMITS } from "@tutor/contracts";
import { serverEnv } from "@/lib/config";
import { finalizeSessionRecord } from "@/lib/db/sessions";

export const runtime = "nodejs";

const CostRow = z.object({
  meter: z.string().min(1), provider: z.string().nullable().optional(), model: z.string().nullable().optional(),
  units: z.number().nonnegative(), unitType: z.string().min(1), meteredUsd: z.number().nonnegative().nullable(),
  inputTokens:z.number().int().nonnegative().optional(), cachedInputTokens:z.number().int().nonnegative().optional(), outputTokens:z.number().int().nonnegative().optional(),
  rateVersion:z.string().nullable().optional(), pricingStatus:z.enum(LIMITS.enums.pricingStatus).optional(),
}).superRefine((row,ctx) => {
  if (row.meteredUsd === null && row.pricingStatus !== "unpriced") ctx.addIssue({code:"custom",message:"null cost requires unpriced status"});
  if (row.pricingStatus === "unpriced" && row.meteredUsd !== null) ctx.addIssue({code:"custom",message:"unpriced cost must be null"});
  if ((row.cachedInputTokens ?? 0) > (row.inputTokens ?? 0)) ctx.addIssue({code:"custom",message:"cached tokens must be a subset of input tokens"});
});
const milliseconds = z.number().int().nonnegative();
/**
 * How fast the tutor answered, as the worker measured it. The voice loop (`turns`, its median
 * and 95th percentile) is there when the learner spoke and was answered: LiveKit measures it
 * only for a reply to spoken words, so a session typed throughout carries the model's and the
 * voice's first times alone. At least one time is carried.
 */
const Latency = z.strictObject({
  turns: z.number().int().positive().optional(), voiceLoopP50Ms: milliseconds.optional(), voiceLoopP95Ms: milliseconds.optional(),
  llmFirstTokenP95Ms: milliseconds.optional(), speechFirstByteP95Ms: milliseconds.optional(), endOfTurnP95Ms: milliseconds.optional(),
}).superRefine((latency, ctx) => {
  const loop = [latency.turns, latency.voiceLoopP50Ms, latency.voiceLoopP95Ms].filter((value) => value !== undefined);
  if (loop.length !== 0 && loop.length !== 3) ctx.addIssue({ code: "custom", message: "the voice loop is turns, voiceLoopP50Ms and voiceLoopP95Ms together" });
  if (Object.keys(latency).length === 0) ctx.addIssue({ code: "custom", message: "latency carries at least one time" });
});
/**
 * What the learner record keeps of this lesson: its target states as the worker's
 * TargetStates writes them, and the learner's preferences. Stored only while
 * LIMITS.lesson.pedagogy.learnerRecord is true; bounded like a checkpoint.
 */
const LearnerRecord = z.strictObject({
  lessonPlanId: z.string().min(1).max(LIMITS.session.blueprint.maxIdChars),
  targets: z.record(z.string(), z.unknown()),
  preferences: z.record(z.string(), z.unknown()),
}).refine((record) => Buffer.byteLength(JSON.stringify(record)) <= LIMITS.materials.checkpoint.maxPayloadBytes, {
  message: "learner record exceeds the checkpoint payload bound",
});
const EndRecord = z.object({
  sessionId: z.string().uuid(), tenantId: z.string().min(1), endReason: z.string().min(1),
  durationSeconds: z.number().int().nonnegative(), cursorUnitId: z.string().min(1), cursorStepId: z.string().min(1),
  cursorCheckpoint: z.enum(LIMITS.enums.checkpoint), unitsCompleted: z.number().int().nonnegative(),
  capUsd: z.number().nonnegative().nullable(), capHit: z.boolean(), breakdown: z.array(CostRow),
  workerId:z.string().optional(), leaseGeneration:z.number().int().nonnegative().optional(),
  /** The lesson as it went: the files the learner shared and every exchange, in order. */
  summary: z.string().max(LIMITS.lesson.memory.maxRecordChars).optional(),
  latency: Latency.optional(),
  learnerRecord: LearnerRecord.optional(),
});

function authorised(request: Request): boolean {
  const expected = serverEnv.WORKER_SHARED_SECRET ?? serverEnv.LIVEKIT_API_SECRET;
  const supplied = request.headers.get("authorization")?.replace(/^Bearer\s+/i, "") ?? "";
  const left = Buffer.from(expected); const right = Buffer.from(supplied);
  return left.length === right.length && left.length > 0 && timingSafeEqual(left, right);
}

export async function POST(request: Request, context: { params: Promise<{ sessionId: string }> }) {
  if (!authorised(request)) return NextResponse.json({ code: "worker_unauthorized", message: "worker authentication failed" }, { status: 401 });
  const parsed = EndRecord.safeParse(await request.json().catch(() => null));
  if (!parsed.success) {
    // Which fields were refused, never their values: without this a lost session record
    // (the worker only sees "400") cannot be diagnosed after the fact.
    console.warn("[session] end record refused: " + parsed.error.issues.map((issue) => `${issue.path.join(".")}: ${issue.message}`).join("; "));
    return NextResponse.json({ code: "malformed_request", message: "session end record is invalid" }, { status: 400 });
  }
  const { sessionId } = await context.params;
  if (sessionId !== parsed.data.sessionId) return NextResponse.json({ code: "session_mismatch", message: "session id does not match route" }, { status: 403 });
  const written = await finalizeSessionRecord(parsed.data);
  return written ? new NextResponse(null, { status: 204 }) : NextResponse.json({ code: "persistence_unavailable", message: "session record was not persisted" }, { status: 503 });
}
