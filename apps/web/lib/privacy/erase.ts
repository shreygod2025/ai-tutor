/**
 * Erasing a learner's data.
 *
 * A session holds two kinds of thing. What the learner did and who they were: their id, the
 * lesson's written summary, the launch context TCY sent, the checkpoint with the lesson's
 * memory, the turn journal with every word of the lesson, the answers' judgements, and the
 * files they uploaded. And what the session cost:
 * its timing, meters and latency. Erasing removes the first kind and keeps the second, so
 * the cost export still reconciles to provider invoices and names nobody.
 *
 * The uploads go first. If the object store fails, nothing is marked erased and the call
 * can be made again; erasing a session twice is the same as erasing it once. The rows go in
 * one transaction that holds the session row FOR UPDATE first, so no journal append can
 * write after it.
 */
import { LIMITS } from "@tutor/contracts";

import { query, withTransaction } from "@/lib/db/client";
import { ServiceError } from "@/lib/lessons/http";
import { InvalidKeyTokenError, sessionAssetPrefix } from "@/lib/storage/assetKey";
import { getStorage } from "@/lib/storage/storage";

const PRIVACY = LIMITS.privacy;

/** `erased`, or why not: no such session in this tenant, or a lesson still running. */
export type Erasure = "erased" | "unknown" | "in_progress";

/** Tables keyed by session that hold only learner data, children before their parent. */
const LEARNER_TABLES = [
  "session_turns",
  "session_checkpoint_operations",
  "session_checkpoints",
  "session_dispatches",
  "session_entry_tickets",
  "session_materials",
  "session_lessons",
  "session_context",
  "session_judgements",
] as const;

/** Erase one session of `tenantId`. */
export async function eraseSession(tenantId: string, sessionId: string): Promise<Erasure> {
  const found = await query<{ in_progress: boolean }>(
    `SELECT (ended_at IS NULL AND started_at > clock_timestamp() - ($3 * interval '1 second')) AS in_progress
     FROM sessions WHERE id=$1 AND tenant_id=$2`,
    [sessionId, tenantId, PRIVACY.abandonedAfterSeconds],
  );
  if (found === undefined) throw new ServiceError("persistence_unavailable", 503);
  if (!found.length) return "unknown";
  if (found[0].in_progress) return "in_progress";

  let uploads: string | null = null;
  try {
    uploads = sessionAssetPrefix({ tenantId, sessionId });
  } catch (error) {
    // A tenant whose name cannot be part of a storage key never stored an upload.
    if (!(error instanceof InvalidKeyTokenError)) throw error;
  }
  if (uploads) await getStorage().deletePrefix(uploads);
  const done = await withTransaction(async (db) => {
    // The session row is held before anything is deleted. A journal append holds it FOR
    // SHARE while its rows go in (lib/db/turns.ts): one in flight finishes first and its
    // rows are deleted below; one that comes later waits and then finds the session erased.
    await db.query("SELECT 1 FROM sessions WHERE id=$1 AND tenant_id=$2 FOR UPDATE", [
      sessionId,
      tenantId,
    ]);
    for (const table of LEARNER_TABLES)
      await db.query(`DELETE FROM ${table} WHERE session_id=$1`, [sessionId]);
    await db.query(
      `UPDATE sessions SET user_id=$3, host_session_id=NULL, summary=NULL, notes_snapshot_path=NULL,
         erased_at=COALESCE(erased_at, clock_timestamp()), updated_at=NOW()
       WHERE id=$1 AND tenant_id=$2`,
      [sessionId, tenantId, PRIVACY.erasedStudentId],
    );
    return true;
  });
  if (!done) throw new ServiceError("persistence_unavailable", 503);
  return "erased";
}

/**
 * Erase every session of one learner in `tenantId`, and their learner record; a lesson
 * still running is left.
 */
export async function eraseStudent(
  tenantId: string,
  studentId: string,
): Promise<{ erased: number; inProgress: number }> {
  const sessions = await query<{ id: string }>(
    "SELECT id FROM sessions WHERE tenant_id=$1 AND user_id=$2 AND erased_at IS NULL",
    [tenantId, studentId],
  );
  if (sessions === undefined) throw new ServiceError("persistence_unavailable", 503);
  const profile = await query("DELETE FROM learner_profile WHERE tenant_id=$1 AND student_id=$2", [
    tenantId,
    studentId,
  ]);
  if (profile === undefined) throw new ServiceError("persistence_unavailable", 503);
  const counts = { erased: 0, inProgress: 0 };
  for (const { id } of sessions) {
    const outcome = await eraseSession(tenantId, id);
    if (outcome === "erased") counts.erased += 1;
    if (outcome === "in_progress") counts.inProgress += 1;
  }
  return counts;
}

const RECEIPTS = LIMITS.materials.checkpoint;

/*
 * The sweep's cutoffs are `now()`, the statement's own instant, never `clock_timestamp()`:
 * a volatile cutoff cannot bound an index scan, and the scan would then read every row the
 * index holds whenever fewer than a batch are due, which is every sweep's last call.
 */

/**
 * Checkpoint receipts older than `idempotencyRetentionSeconds`, at most `receiptSweepBatch`
 * in one call. A receipt answers a worker that sends the same operation again, which it does
 * only within that request's retries; one this old answers nothing, and no later operation
 * of its session reads it.
 */
async function sweepReceipts(): Promise<{ deleted: number; remaining: boolean }> {
  const deleted = await query<{ n: number }>(
    `WITH expired AS (
       SELECT session_id, operation_id FROM session_checkpoint_operations
       WHERE created_at < now() - ($1 * interval '1 second') LIMIT $2
     ), gone AS (
       DELETE FROM session_checkpoint_operations o USING expired e
       WHERE o.session_id=e.session_id AND o.operation_id=e.operation_id RETURNING 1
     )
     SELECT count(*)::int AS n FROM gone`,
    [RECEIPTS.idempotencyRetentionSeconds, RECEIPTS.receiptSweepBatch],
  );
  if (deleted === undefined) throw new ServiceError("persistence_unavailable", 503);
  const n = deleted[0]?.n ?? 0;
  return { deleted: n, remaining: n >= RECEIPTS.receiptSweepBatch };
}

/**
 * The retention sweep: erase the oldest sessions that started more than
 * `LIMITS.privacy.retentionDays` ago, at most `sweepBatch` in one call, as many learner
 * records not written for that long, and expired checkpoint receipts (`sweepReceipts`).
 * `remaining` says whether another call has work to do.
 */
export async function sweepExpired(): Promise<{
  erased: number;
  receipts: number;
  remaining: boolean;
}> {
  const profiles = await query<{ student_id: string }>(
    `DELETE FROM learner_profile WHERE (tenant_id, student_id) IN (
       SELECT tenant_id, student_id FROM learner_profile
       WHERE updated_at < now() - ($1 * interval '1 day')
       ORDER BY updated_at LIMIT $2
     ) RETURNING student_id`,
    [PRIVACY.retentionDays, PRIVACY.sweepBatch],
  );
  if (profiles === undefined) throw new ServiceError("persistence_unavailable", 503);
  const due = await query<{ id: string; tenant_id: string }>(
    `SELECT id, tenant_id FROM sessions
     WHERE erased_at IS NULL AND started_at < now() - ($1 * interval '1 day')
     ORDER BY started_at LIMIT $2`,
    [PRIVACY.retentionDays, PRIVACY.sweepBatch + 1],
  );
  if (due === undefined) throw new ServiceError("persistence_unavailable", 503);
  let erased = 0;
  for (const session of due.slice(0, PRIVACY.sweepBatch))
    if ((await eraseSession(session.tenant_id, session.id)) === "erased") erased += 1;
  const receipts = await sweepReceipts();
  return {
    erased,
    receipts: receipts.deleted,
    remaining:
      due.length > PRIVACY.sweepBatch || profiles.length >= PRIVACY.sweepBatch || receipts.remaining,
  };
}
