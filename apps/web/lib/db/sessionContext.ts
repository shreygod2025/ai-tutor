import { AgentDispatchHandoffSchema, LIMITS, type AgentDispatchHandoff, type LessonStatus } from "@tutor/contracts";
import { query } from "./client";

export async function saveSessionContext(handoff: AgentDispatchHandoff, launchId: string, digest: string) {
  const result = await query(
    "INSERT INTO session_context(session_id,tenant_id,launch_id,launch_sha256,handoff) VALUES($1,$2,$3,$4,$5::jsonb) RETURNING session_id",
    [handoff.sessionId, handoff.tenantId, launchId, digest, JSON.stringify(handoff)],
  );
  if (!result?.length) throw new Error("session context persistence unavailable");
}

export async function loadSessionContext(sessionId: string, tenantId: string) {
  const result = await query<{ handoff: unknown }>(
    `SELECT c.handoff FROM session_context c
     JOIN sessions s ON s.id=c.session_id AND s.tenant_id=c.tenant_id
     WHERE c.session_id=$1 AND c.tenant_id=$2 AND s.ended_at IS NULL
       AND c.created_at + ($3 * interval '1 second') > NOW()
       AND NOT EXISTS (SELECT 1 FROM session_checkpoints k WHERE k.session_id=c.session_id AND k.deadline_at<=NOW())
       AND NOT EXISTS (SELECT 1 FROM session_materials m JOIN approved_materials a ON a.id=m.material_id WHERE m.session_id=c.session_id AND a.status='revoked')`,
    [sessionId, tenantId, LIMITS.livekit.tokenTtlSeconds],
  );
  if (!result) throw new Error("session context persistence unavailable");
  return result[0] ? AgentDispatchHandoffSchema.parse(result[0].handoff) : null;
}

/** What the learner record holds for one lesson: its saved target states (or null) and the learner's preferences. */
export type LearnerRecordRead = {
  targets: Record<string, unknown> | null;
  preferences: Record<string, unknown>;
};

/** The id the learner record keys a lesson by: the launch's own, else the lesson it is pinned to (the worker's `lesson_plan_id`). */
export function learnerRecordPlanId(handoff: AgentDispatchHandoff): string {
  return handoff.launch.lessonPlanId ?? handoff.launch.lesson?.lessonId ?? "";
}

const isObject = (value: unknown): value is Record<string, unknown> =>
  typeof value === "object" && value !== null && !Array.isArray(value);

/**
 * The learner record a session starts from: the handoff's learner, in its tenant, and that
 * lesson plan's target states. Read only while `LIMITS.lesson.pedagogy.learnerRecord` is
 * true; the caller checks.
 */
export async function loadLearnerRecord(handoff: AgentDispatchHandoff): Promise<LearnerRecordRead> {
  const result = await query<{ targets: unknown; preferences: unknown }>(
    "SELECT targets -> $3::text AS targets, preferences FROM learner_profile WHERE tenant_id=$1 AND student_id=$2",
    [handoff.tenantId, handoff.studentId, learnerRecordPlanId(handoff)],
  );
  if (!result) throw new Error("session context persistence unavailable");
  const row = result[0];
  return {
    targets: isObject(row?.targets) ? row.targets : null,
    preferences: isObject(row?.preferences) ? row.preferences : {},
  };
}

/** The worker's word on an uploaded lesson's compile: `ready` unlocks "Start lesson". */
export async function saveLessonStatus(sessionId: string, tenantId: string, status: LessonStatus) {
  const result = await query(
    "UPDATE session_context SET lesson_status=$3::jsonb WHERE session_id=$1 AND tenant_id=$2 RETURNING session_id",
    [sessionId, tenantId, JSON.stringify(status)],
  );
  if (!result) throw new Error("session context persistence unavailable");
  return result.length > 0;
}

export async function loadLessonStatus(sessionId: string, tenantId: string): Promise<LessonStatus | null> {
  const result = await query<{ lesson_status: unknown }>(
    "SELECT lesson_status FROM session_context WHERE session_id=$1 AND tenant_id=$2",
    [sessionId, tenantId],
  );
  if (!result) throw new Error("session context persistence unavailable");
  const raw = result[0]?.lesson_status;
  if (!raw || typeof raw !== "object") return null;
  const status = raw as { state?: unknown; error?: unknown };
  if (typeof status.state !== "string" || !(LIMITS.enums.lessonStatus as readonly string[]).includes(status.state)) return null;
  return { state: status.state as LessonStatus["state"], ...(typeof status.error === "string" ? { error: status.error } : {}) };
}

/** The launch a session was made from, whether or not the session has ended: the learner's name for the notes. */
export async function readSessionHandoff(sessionId: string, tenantId: string): Promise<AgentDispatchHandoff | null> {
  const result = await query<{ handoff: unknown }>(
    "SELECT handoff FROM session_context WHERE session_id=$1 AND tenant_id=$2",
    [sessionId, tenantId],
  );
  if (!result) throw new Error("session context persistence unavailable");
  const parsed = result[0] ? AgentDispatchHandoffSchema.safeParse(result[0].handoff) : null;
  return parsed?.success ? parsed.data : null;
}
