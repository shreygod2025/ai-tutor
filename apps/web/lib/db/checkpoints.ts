import { createHash } from "node:crypto";
import { AgentDispatchHandoffSchema, canonicalLaunchJson, LIMITS } from "@tutor/contracts";
import { withTransaction, query } from "./client";
import { ServiceError } from "@/lib/lessons/http";

/** The digest of a checkpoint request, over its canonical JSON, keyed by operation id. */
function sha256(value: unknown): string {
  return createHash("sha256").update(canonicalLaunchJson(value)).digest("hex");
}

export interface CheckpointRow {
  revision: number;
  worker_id: string | null;
  lease_generation: number;
  lease_expires_at: Date | null;
  first_joined_at: Date | null;
  deadline_at: Date | null;
  checkpoint: unknown;
}
function project(row: CheckpointRow, sessionEnded = false) {
  return {
    revision: row.revision,
    workerId: row.worker_id,
    leaseGeneration: row.lease_generation,
    firstJoinedAt: row.first_joined_at?.toISOString() ?? null,
    deadlineAt: row.deadline_at?.toISOString() ?? null,
    checkpoint: row.checkpoint,
    sessionEnded,
  };
}

/** Claim and join reach only an open session whose lesson is not revoked; `c` and `s` are
 * the session's context and record. */
const OPEN_SESSION = `s.ended_at IS NULL
  AND NOT EXISTS (SELECT 1 FROM session_materials sm JOIN approved_materials a ON a.id=sm.material_id WHERE sm.session_id=c.session_id AND a.status='revoked')`;

/**
 * A session that ended in a way the learner can come back from (`LIMITS.enums.
 * resumableEndReason`: an error, a voice that failed, a browser that was gone when the room
 * closed) is open again while its deadline has not passed, its launch is still in its
 * window and its lesson is not revoked. `$3` is that list of reasons.
 */
const RESUMABLE_SESSION = `s.ended_at IS NOT NULL AND s.erased_at IS NULL AND s.end_reason = ANY($3::text[])
  AND NOT EXISTS (SELECT 1 FROM session_checkpoints k WHERE k.session_id=s.id AND k.tenant_id=s.tenant_id AND k.deadline_at<=clock_timestamp())
  AND EXISTS (SELECT 1 FROM session_context c WHERE c.session_id=s.id AND c.tenant_id=s.tenant_id
    AND c.created_at + ($4 * interval '1 second') > clock_timestamp())
  AND NOT EXISTS (SELECT 1 FROM session_materials sm JOIN approved_materials a ON a.id=sm.material_id WHERE sm.session_id=s.id AND a.status='revoked')`;

/**
 * Reopen a resumable session, in one statement. A learner who joined gets a tutor again
 * however often the session was dispatched: the count that bounds the watchdog starts over
 * for the reopened lesson. Returns a row when the session was ended and is open again.
 */
const REOPEN_SESSION = `WITH reopened AS (
    UPDATE sessions s SET ended_at=NULL, end_reason=NULL, updated_at=NOW()
    WHERE s.id=$1 AND s.tenant_id=$2 AND ${RESUMABLE_SESSION} RETURNING s.id, s.tenant_id
  ), reset AS (
    UPDATE session_dispatches d SET attempts=0, updated_at=clock_timestamp()
    FROM reopened r WHERE d.session_id=r.id AND d.tenant_id=r.tenant_id
    AND EXISTS (SELECT 1 FROM session_checkpoints k WHERE k.session_id=d.session_id AND k.tenant_id=d.tenant_id AND k.first_joined_at IS NOT NULL)
  )
  SELECT id FROM reopened`;

function reopenParams(sessionId: string, tenantId: string) {
  return [sessionId, tenantId, [...LIMITS.enums.resumableEndReason], LIMITS.livekit.tokenTtlSeconds];
}

type Queryable = { query: (text: string, params: unknown[]) => Promise<{ rows: unknown[] }> };

/** Reopen inside a caller's transaction: true when the session was ended and is open again. */
async function reopenWith(db: Queryable, sessionId: string, tenantId: string): Promise<boolean> {
  const reopened = await db.query(REOPEN_SESSION, reopenParams(sessionId, tenantId));
  return reopened.rows.length > 0;
}

/**
 * The learner is back (a reload, Rejoin) at a session that ended in a way they can come
 * back from, before its deadline: it is open again, and the tutor dispatched for it claims
 * the checkpoint and carries on where the lesson stopped. Anything else is left as it is.
 */
export async function reopenSession(sessionId: string, tenantId: string): Promise<boolean> {
  const reopened = await withTransaction((db) => reopenWith(db, sessionId, tenantId));
  if (reopened === undefined) throw new Error("checkpoint persistence unavailable");
  return reopened;
}

export async function readCheckpoint(sessionId: string, tenantId: string) {
  // A worker reads before it claims: a session it may reopen reads as open.
  const authorized = await query(
    `SELECT c.handoff FROM session_context c JOIN sessions s ON s.id=c.session_id AND s.tenant_id=c.tenant_id
     WHERE c.session_id=$1 AND c.tenant_id=$2 AND ((${OPEN_SESSION}) OR (${RESUMABLE_SESSION}))`,
    reopenParams(sessionId, tenantId),
  );
  if (!authorized) throw new Error("checkpoint persistence unavailable");
  if (!authorized.length) throw new ServiceError("session_not_found", 404);
  const rows = await query<CheckpointRow>(
    "SELECT * FROM session_checkpoints WHERE session_id=$1 AND tenant_id=$2",
    [sessionId, tenantId],
  );
  if (!rows) throw new Error("checkpoint persistence unavailable");
  return rows[0]
    ? project(rows[0])
    : {
        revision: 0,
        workerId: null,
        leaseGeneration: 0,
        firstJoinedAt: null,
        deadlineAt: null,
        checkpoint: null,
      };
}
export interface CheckpointOperation {
  tenantId: string;
  workerId: string;
  operationId: string;
  expectedRevision: number;
  leaseGeneration?: number;
  operation: "claim" | "save" | "join";
  checkpoint?: Record<string, unknown>;
}

/**
 * What an operation's receipt keeps for an idempotent retry: everything the response says
 * except the checkpoint, which the row holds.
 */
interface Receipt {
  revision: number;
  workerId: string | null;
  leaseGeneration: number;
  firstJoinedAt: string | null;
  deadlineAt: string | null;
  sessionEnded: boolean;
  lastOpeningId?: string;
}

/** The fields the fencing reads from a session's checkpoint row. */
type Fence = Omit<CheckpointRow, "checkpoint">;

/** A session with no checkpoint row is fenced as an empty one. */
const EMPTY_ROW: Fence = {
  revision: 0,
  worker_id: null,
  lease_generation: 0,
  lease_expires_at: null,
  first_joined_at: null,
  deadline_at: null,
};

interface Locked extends Fence {
  handoff: unknown;
  ended_at: Date | null;
  now: Date;
  prior_sha256: string | null;
  prior_response: Receipt | null;
  prior_checkpoint: unknown;
  last_opening_id?: string | null;
}

/** This learner's most recent retained opening for the same lesson, from another session. */
const PRIOR_OPENING = `SELECT previous.checkpoint #>> '{lesson,openingSelection,variantId}'
  FROM sessions current_session
  JOIN session_lessons current_lesson ON current_lesson.session_id=current_session.id
    AND current_lesson.tenant_id=current_session.tenant_id
  JOIN sessions prior_session ON prior_session.tenant_id=current_session.tenant_id
    AND prior_session.user_id=current_session.user_id AND prior_session.id<>current_session.id
  JOIN session_lessons prior_lesson ON prior_lesson.session_id=prior_session.id
    AND prior_lesson.tenant_id=prior_session.tenant_id
    AND prior_lesson.lesson_id=current_lesson.lesson_id
  JOIN session_checkpoints previous ON previous.session_id=prior_session.id
    AND previous.tenant_id=prior_session.tenant_id
  WHERE current_session.id=$1 AND current_session.tenant_id=$2
    AND current_session.erased_at IS NULL AND prior_session.erased_at IS NULL
    AND previous.first_joined_at IS NOT NULL
    AND NULLIF(previous.checkpoint #>> '{lesson,openingSelection,variantId}', '') IS NOT NULL
  ORDER BY previous.first_joined_at DESC, prior_session.id DESC LIMIT 1`;

/**
 * Authorize, lock the checkpoint row and read this operation's receipt in one statement.
 * Save needs only the session to exist (final accounting may land after the deadline or a
 * revocation); claim and join need it open. The row is locked in the CTE, so the clock read
 * by the outer select is taken once the lock is held, whether the writer it waited behind
 * committed or rolled back: the same instant a separate `SELECT clock_timestamp()` after the
 * lock gave. The checkpoint itself is read only for a replay. A claim also reads the
 * learner's previous opening.
 */
function lockStatement(operation: CheckpointOperation["operation"]): string {
  return `WITH k AS (
      SELECT revision,worker_id,lease_generation,lease_expires_at,first_joined_at,deadline_at,checkpoint
      FROM session_checkpoints WHERE session_id=$1 AND tenant_id=$2 FOR UPDATE
    )
    SELECT c.handoff, s.ended_at, clock_timestamp() AS now,
      k.revision, k.worker_id, k.lease_generation, k.lease_expires_at, k.first_joined_at, k.deadline_at,
      o.request_sha256 AS prior_sha256, o.response_json AS prior_response,
      CASE WHEN o.operation_id IS NULL THEN NULL ELSE k.checkpoint END AS prior_checkpoint
      ${operation === "claim" ? `, (${PRIOR_OPENING}) AS last_opening_id` : ""}
    FROM session_context c
    JOIN sessions s ON s.id=c.session_id AND s.tenant_id=c.tenant_id
    CROSS JOIN k
    LEFT JOIN session_checkpoint_operations o ON o.session_id=c.session_id AND o.operation_id=$3
    WHERE c.session_id=$1 AND c.tenant_id=$2${operation === "save" ? "" : ` AND ${OPEN_SESSION}`}`;
}

/** The authorization alone, for a session the lock found no checkpoint row for. */
function authorizeStatement(operation: CheckpointOperation["operation"]): string {
  return `SELECT c.handoff, s.ended_at, clock_timestamp() AS now
    FROM session_context c JOIN sessions s ON s.id=c.session_id AND s.tenant_id=c.tenant_id
    WHERE c.session_id=$1 AND c.tenant_id=$2${operation === "save" ? "" : ` AND ${OPEN_SESSION}`}`;
}

/** A claim creates the row it fences, for a session that has a launch context. */
const INSERT_IF_MISSING = `INSERT INTO session_checkpoints(session_id,tenant_id)
  SELECT $1,$2 WHERE EXISTS (SELECT 1 FROM session_context WHERE session_id=$1 AND tenant_id=$2)
  ON CONFLICT DO NOTHING`;

/**
 * A receipt read after the lock is held. The lock statement reads receipts as they stood
 * when it began, so a retry that waited behind its own first attempt finds that attempt's
 * receipt here.
 */
const RECEIPT = `SELECT o.request_sha256 AS prior_sha256, o.response_json AS prior_response,
    k.revision, k.checkpoint AS prior_checkpoint
  FROM session_checkpoint_operations o JOIN session_checkpoints k ON k.session_id=o.session_id
  WHERE o.session_id=$1 AND o.operation_id=$2`;

/**
 * The fenced write, its receipt and the prune of older receipts, in one statement. The
 * update matches only the revision the fencing checked; the stored checkpoint is returned
 * only when the request carried none. The prune cannot see the receipt inserted beside it,
 * so it keeps one fewer of the earlier ones.
 */
const WRITE = `WITH saved AS (
    UPDATE session_checkpoints SET revision=revision+1,worker_id=$3,lease_generation=$4,
      lease_expires_at=clock_timestamp()+($5 * interval '1 second'),first_joined_at=$6,deadline_at=$7,
      checkpoint=CASE WHEN $8::boolean THEN $9::jsonb ELSE checkpoint END,updated_at=clock_timestamp()
    WHERE session_id=$1 AND tenant_id=$2 AND revision=$10
    RETURNING revision, CASE WHEN $8::boolean THEN NULL ELSE checkpoint END AS checkpoint
  ), receipt AS (
    INSERT INTO session_checkpoint_operations(session_id,operation_id,request_sha256,response_json)
    SELECT $1::uuid,$11::uuid,$12::text,$13::jsonb FROM saved
    ON CONFLICT (session_id,operation_id) DO NOTHING
    RETURNING operation_id
  ), pruned AS (
    DELETE FROM session_checkpoint_operations WHERE session_id=$1 AND operation_id IN
      (SELECT operation_id FROM session_checkpoint_operations WHERE session_id=$1
       ORDER BY created_at DESC OFFSET $14)
  )
  SELECT saved.revision, saved.checkpoint, EXISTS (SELECT 1 FROM receipt) AS receipted FROM saved`;

/** A repeated operation id: its receipt, with the checkpoint as stored when nothing was
 * written since, else null. A different body under the same id is a conflict. */
function replay(
  digest: string,
  prior: { prior_sha256: string; prior_response: Receipt; prior_checkpoint: unknown; revision: number },
) {
  if (prior.prior_sha256 !== digest) throw new ServiceError("operation_conflict", 409);
  const receipt = prior.prior_response;
  return {
    ...receipt,
    checkpoint: prior.revision === receipt.revision ? (prior.prior_checkpoint ?? null) : null,
  };
}

/**
 * The fencing, in order: the expected revision, a claim or join past the deadline, then
 * the lease. Returns the lease generation the write takes.
 */
function fence(row: Fence, input: CheckpointOperation, now: Date): number {
  if (row.revision !== input.expectedRevision) throw new ServiceError("checkpoint_conflict", 409);
  if (input.operation !== "save" && row.deadline_at && row.deadline_at <= now)
    throw new ServiceError("session_expired", 410);
  if (input.operation === "claim") {
    if (row.worker_id !== input.workerId && row.lease_expires_at && row.lease_expires_at > now)
      throw new ServiceError("worker_lease_held", 409);
    return row.lease_generation + 1;
  }
  if (
    row.worker_id !== input.workerId ||
    input.leaseGeneration !== row.lease_generation ||
    !row.lease_expires_at ||
    row.lease_expires_at <= now
  ) {
    throw new ServiceError("worker_lease_lost", 409);
  }
  return row.lease_generation;
}

/**
 * Claim, join or save a session's checkpoint under its fencing: the tenant's session (open,
 * for claim and join), the expected revision, the worker's lease and its generation, the
 * deadline for claim and join, and the operation id for an idempotent retry. A save is two
 * statements (the lock, the write); a claim reopens and creates the row first.
 */
export async function changeCheckpoint(sessionId: string, input: CheckpointOperation) {
  const response = await withTransaction(async (db) => {
    // A worker claiming a session that ended in a way the learner can come back from
    // reopens it: the claim and the reopen commit together or not at all.
    if (input.operation === "claim") {
      await reopenWith(db, sessionId, input.tenantId);
      await db.query(INSERT_IF_MISSING, [sessionId, input.tenantId]);
    }
    const requestDigest = sha256(input);
    const locked = await db.query<Locked>(lockStatement(input.operation), [
      sessionId,
      input.tenantId,
      input.operationId,
    ]);
    const row = locked.rows[0];
    if (!row) {
      const authorized = await db.query<{ handoff: unknown; now: Date }>(
        authorizeStatement(input.operation),
        [sessionId, input.tenantId],
      );
      if (!authorized.rows[0]) throw new ServiceError("session_not_found", 404);
      AgentDispatchHandoffSchema.parse(authorized.rows[0].handoff);
      // No row: no receipt can exist (receipts reference it), and the fencing refuses an
      // empty row to every save and join.
      fence(EMPTY_ROW, input, authorized.rows[0].now);
      throw new ServiceError("checkpoint_conflict", 409);
    }
    AgentDispatchHandoffSchema.parse(row.handoff);
    if (row.prior_sha256 && row.prior_response)
      return replay(requestDigest, {
        prior_sha256: row.prior_sha256,
        prior_response: row.prior_response,
        prior_checkpoint: row.prior_checkpoint,
        revision: row.revision,
      });
    if (row.revision !== input.expectedRevision) {
      const late = await db.query<{
        prior_sha256: string;
        prior_response: Receipt;
        prior_checkpoint: unknown;
        revision: number;
      }>(RECEIPT, [sessionId, input.operationId]);
      if (late.rows[0]) return replay(requestDigest, late.rows[0]);
    }
    const generation = fence(row, input, row.now);
    // A lesson takes the time it needs: the launch's duration is TCY's planned length and
    // ends nothing. The deadline is the session's safety stop, from the learner's first join.
    const stopSeconds = LIMITS.session.safetyStopMinutes * LIMITS.session.secondsPerMinute;
    const joined = row.first_joined_at ?? (input.operation === "join" ? row.now : null);
    const deadline =
      row.deadline_at ?? (joined ? new Date(joined.getTime() + stopSeconds * 1000) : null);
    const receipt: Receipt = {
      revision: row.revision + 1,
      workerId: input.workerId,
      leaseGeneration: generation,
      firstJoinedAt: joined?.toISOString() ?? null,
      deadlineAt: deadline?.toISOString() ?? null,
      sessionEnded: Boolean(row.ended_at),
      // Reuse retained session evidence rather than keeping a separate learner profile.
      // Only the exact previous opening id crosses this internal worker boundary.
      ...(input.operation === "claim" ? { lastOpeningId: row.last_opening_id ?? "" } : {}),
    };
    const written = await db.query<{ revision: number; checkpoint: unknown; receipted: boolean }>(
      WRITE,
      [
        sessionId,
        input.tenantId,
        input.workerId,
        generation,
        LIMITS.materials.checkpoint.leaseSeconds,
        joined,
        deadline,
        input.checkpoint !== undefined,
        JSON.stringify(input.checkpoint ?? null),
        input.expectedRevision,
        input.operationId,
        requestDigest,
        JSON.stringify(receipt),
        LIMITS.materials.checkpoint.maxIdempotencyEntries - 1,
      ],
    );
    const saved = written.rows[0];
    if (!saved) throw new ServiceError("checkpoint_conflict", 409);
    if (!saved.receipted) throw new ServiceError("operation_conflict", 409);
    const { sessionEnded, lastOpeningId, ...state } = receipt;
    return {
      ...state,
      checkpoint: input.checkpoint !== undefined ? input.checkpoint : (saved.checkpoint ?? null),
      sessionEnded,
      ...(lastOpeningId !== undefined ? { lastOpeningId } : {}),
    };
  });
  if (!response) throw new Error("checkpoint persistence unavailable");
  return response;
}

/**
 * The saved checkpoint as it stands, for the notes: unlike `readCheckpoint` it reads a
 * session that has ended, because the notes are wanted most once the lesson is over.
 */
export async function readCheckpointSnapshot(sessionId: string, tenantId: string): Promise<unknown | null> {
  const rows = await query<{ checkpoint: unknown }>(
    "SELECT checkpoint FROM session_checkpoints WHERE session_id=$1 AND tenant_id=$2",
    [sessionId, tenantId],
  );
  if (!rows) throw new Error("checkpoint persistence unavailable");
  return rows[0]?.checkpoint ?? null;
}
