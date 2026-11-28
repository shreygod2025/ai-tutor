/**
 * Writers for the session-record tables in `migrations/0001_session_records.sql`
 * (BP13 section 2.1).
 *
 * THE CONTRACT OF THIS MODULE: nothing here throws.
 *
 * Every function returns a boolean saying whether the write landed, and logs
 * loudly when it did not. That is a deliberate choice, not laziness — see
 * "Why failures are swallowed" below. Callers on the session path must be able
 * to ignore the return value safely.
 */
import { createHash, randomUUID } from "node:crypto";
import { LIMITS } from "@tutor/contracts";
import { isDatabaseConfigured, query, withTransaction } from "@/lib/db/client";

/* -------------------------------------------------------------------------- */
/* Why failures are swallowed                                                  */
/* -------------------------------------------------------------------------- */
/*
 * A session record is a billing and audit artefact. It is not on the path that
 * lets a student talk to a tutor: the LiveKit room, the room token and the
 * lesson plan are all resolved without touching Postgres.
 *
 * So the failure modes are not symmetric. If the database is down and we throw,
 * a demo in front of the Client dies on a container nobody started, and the
 * visible fault is "the tutor is broken" rather than "billing rows are missing".
 * If the database is down and we continue, the student's session works and we
 * have lost a row we can reconstruct from LiveKit's own records and the logs.
 *
 * The second failure is strictly cheaper, so it is the one we choose. The price
 * is that a silently missing row must not be silent — hence `console.error` with
 * the session id on every miss, so a gap in `sessions` always has a matching
 * line in the server log.
 *
 * This trade is correct for INSERT-on-init. It is NOT automatically correct for
 * later writers: a cost-cap check that fails open would let a session spend past
 * its cap. Re-decide per call site rather than copying this comment.
 */

/** Everything `sessions` needs at init. Sourced from verified JWT claims. */
export type NewSessionRecord = {
  /** Primary key. The `sessionId` already minted for the LiveKit room. */
  sessionId: string;
  /**
   * Tenant. MUST be the JWT `org` claim.
   *
   * SECURITY, NON-NEGOTIABLE (P-R02): this value never comes from the request
   * body, a query parameter, or a header. `org` is signed by TCY; a body field
   * is typed by whoever is calling. Accepting a caller-supplied tenant id here
   * would let any authenticated student write rows into another organisation's
   * data, which is the whole multi-tenant isolation boundary.
   *
   * The only correct source is `claims.org` in
   * `apps/web/app/api/session/initialize/route.ts`.
   */
  tenantId: string;
  /** JWT `sub`. */
  userId: string;
  /** JWT `sid` — the host's own session identifier, for reconciliation with TCY. */
  hostSessionId?: string | null;
  mode: string;
  lessonPlanId?: string | null;
  topicId?: string | null;
  topicTitle?: string | null;
  /** TCY's category the topic was published under; survives an erasure. */
  categoryId?: string | null;
  categoryName?: string | null;
  locale: string;
  characterProfileId?: string | null;
  /** Defaults to now. Explicit so the caller's clock is the one recorded. */
  startedAt?: Date;
};

const INSERT_SESSION = `
  INSERT INTO sessions (
    id, tenant_id, user_id, host_session_id,
    mode, lesson_plan_id, topic_id, topic_title, category_id, category_name, locale, character_profile_id,
    started_at
  )
  VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10, $11, $12, $13)
  ON CONFLICT (id) DO NOTHING
`;

/**
 * INSERT the row for a session that is starting.
 *
 * `ON CONFLICT (id) DO NOTHING` because a retried init with the same session id
 * is a retry, not a second session, and must not 500.
 *
 * @returns true if a write was attempted and succeeded; false if the database is
 *          unconfigured or the write failed. Never throws.
 */
/**
 * How many of a tenant's sessions are in progress: started, with no end record, inside the
 * time a room token is valid. 0 when no database is configured, where nothing is recorded.
 * The cutoff is `now()`, the statement's own instant: a stable value the
 * `(tenant_id, started_at)` index can range over (`clock_timestamp()` is volatile and
 * would make this a scan of every session the tenant has).
 */
export async function countRunningSessions(tenantId: string): Promise<number> {
  const rows = await query<{ running: string }>(
    `SELECT COUNT(*) AS running FROM sessions
     WHERE tenant_id=$1 AND ended_at IS NULL AND started_at > now() - ($2 * interval '1 second')`,
    [tenantId, LIMITS.livekit.tokenTtlSeconds],
  );
  return rows ? Number(rows[0].running) : 0;
}

export async function insertSessionRecord(record: NewSessionRecord): Promise<boolean> {
  if (!isDatabaseConfigured()) {
    return false;
  }
  try {
    await query(INSERT_SESSION, [
      record.sessionId,
      record.tenantId,
      record.userId,
      record.hostSessionId ?? null,
      record.mode,
      record.lessonPlanId ?? null,
      record.topicId ?? null,
      record.topicTitle ?? null,
      record.categoryId ?? null,
      record.categoryName ?? null,
      record.locale,
      record.characterProfileId ?? null,
      record.startedAt ?? new Date(),
    ]);
    return true;
  } catch (err) {
    // Loud, with the session id, so a missing row is always traceable to a line
    // in the log. The session continues regardless — see the note at the top.
    console.error(
      `[db] FAILED to insert session record for sessionId=${record.sessionId} ` +
        `tenantId=${record.tenantId}. The session continues; this row is lost. ` +
        `Cause: ${err instanceof Error ? err.message : String(err)}`,
    );
    return false;
  }
}

/**
 * Hash a student's answer for storage.
 *
 * PRIVACY, LOAD-BEARING: `session_judgements.student_answer_hash` stores this
 * digest and never the answer itself. The hashing lives here, inside the writer,
 * rather than at the call site, so that there is no code path through which raw
 * student text can reach the table — `insertJudgement` below takes the raw
 * answer and hashes it before it touches SQL, and there is no parameter that
 * would let a caller pass a pre-computed value or opt out.
 *
 * Normalised (trimmed, whitespace-collapsed, lower-cased) so that a genuinely
 * repeated answer hashes the same across retries, which is the only thing the
 * column is for.
 */
export function hashStudentAnswer(answer: string): string {
  const normalised = answer.trim().replace(/\s+/g, " ").toLowerCase();
  return createHash("sha256").update(normalised, "utf8").digest("hex");
}

/** One judged answer. Note the field is the RAW answer — it is hashed on the way in. */
export type NewJudgementRecord = {
  sessionId: string;
  turnId: string;
  stepId?: string | null;
  /** Raw student text. Hashed by `hashStudentAnswer` here; never stored as given. */
  studentAnswer?: string | null;
  correctness?: number | null;
  relevance?: number | null;
  completeness?: number | null;
  /** One of limits.json `enums.judgementAction`. */
  action?: string | null;
  /**
   * Computed by the worker's `compute_praise_allowed`, never taken from model
   * output. This column records what the code decided so that a wrongly-praised
   * wrong answer is auditable after the fact.
   */
  praiseAllowed?: boolean | null;
};

const INSERT_JUDGEMENT = `
  INSERT INTO session_judgements (
    id, session_id, turn_id, step_id,
    student_answer_hash, correctness, relevance, completeness, action, praise_allowed
  )
  VALUES ($1, $2, $3, $4, $5, $6, $7, $8, $9, $10)
`;

/**
 * Record one judgement. Unused on the Week 1 init path; it is here because the
 * hashing rule above is a property of the schema, and a second writer inventing
 * its own INSERT is exactly how raw answer text would end up in the table.
 *
 * @returns true if the write landed. Never throws.
 */
export async function insertJudgement(record: NewJudgementRecord): Promise<boolean> {
  if (!isDatabaseConfigured()) {
    return false;
  }
  try {
    await query(INSERT_JUDGEMENT, [
      randomUUID(),
      record.sessionId,
      record.turnId,
      record.stepId ?? null,
      record.studentAnswer ? hashStudentAnswer(record.studentAnswer) : null,
      record.correctness ?? null,
      record.relevance ?? null,
      record.completeness ?? null,
      record.action ?? null,
      record.praiseAllowed ?? null,
    ]);
    return true;
  } catch (err) {
    console.error(
      `[db] FAILED to insert judgement for sessionId=${record.sessionId} ` +
        `turnId=${record.turnId}. Cause: ${err instanceof Error ? err.message : String(err)}`,
    );
    return false;
  }
}

/* -------------------------------------------------------------------------- */
/* Session end: the final cursor and the cost breakdown (W2-T08, W2-T19)       */
/* -------------------------------------------------------------------------- */
/*
 * WHY THIS LIVES HERE AND NOT IN THE WORKER.
 *
 * BP13 section 3.3 sketches the worker running `INSERT INTO
 * session_cost_breakdown` itself. It cannot: `workers/agent` declares no
 * Postgres driver (`workers/agent/pyproject.toml`) and adding one would give
 * the voice worker a second I/O dependency it has to survive the loss of,
 * mid-lesson, on a call. `apps/web` is already the only process in this repo
 * that opens a connection, and `lib/db/client.ts` says so in its own header.
 *
 * So the split is: the worker DECIDES what the record says (it holds the cursor
 * — ADR-014 — and the meter tape) and this module WRITES it. The transport
 * between them is the open seam; see the INTEGRATION POINT at the bottom.
 */

/** One row of `session_cost_breakdown`. Mirrors the worker's `CostBreakdownRow`. */
export type FinalCostBreakdownRow = {
  /** 'stt' | 'tts' | 'llm' | 'compute'. */
  meter: string;
  provider?: string | null;
  model?: string | null;
  units: number;
  /** 'seconds' | 'tokens' | 'chars' | 'requests'. */
  unitType: string;
  /** Already rounded by the worker to the `DECIMAL(10, 6)` the column stores. */
  meteredUsd: number | null;
  inputTokens?:number; cachedInputTokens?:number; outputTokens?:number;
  rateVersion?:string|null; pricingStatus?:"priced"|"unpriced";
};

/** What a session looks like once it has stopped. Produced by the worker's `SessionEndRecord`. */
export type FinalSessionRecord = {
  workerId?:string;
  leaseGeneration?:number;
  sessionId: string;
  /**
   * Tenant. MUST be the JWT `org` claim, exactly as on insert (P-R02). It is
   * part of the WHERE clause, not the SET list: an UPDATE that matched on id
   * alone would let a caller who guessed a session id close and re-cost another
   * organisation's session.
   */
  tenantId: string;
  /** One of `sessions.end_reason`, `LIMITS.enums.endReason`: student, completed, timeout, cost_cap, error, no_reply, voice_unavailable. */
  endReason: string;
  durationSeconds?: number | null;
  /** The final lesson cursor. This is the whole of W2-T08. */
  cursorUnitId?: string | null;
  cursorStepId?: string | null;
  /** One of limits.json `enums.checkpoint`. */
  cursorCheckpoint?: string | null;
  unitsCompleted?: number | null;
  capUsd?: number | null;
  /** Reported, never enforced before Week 5. */
  capHit?: boolean | null;
  summary?: string | null;
  /** How fast the tutor answered: percentiles in milliseconds, as the worker measured them. */
  latency?: Record<string, number> | null;
  notesSnapshotPath?: string | null;
  /** Defaults to now. Explicit so the worker's clock is the one recorded. */
  endedAt?: Date;
  /** The meter tape. Empty is legitimate — a session with no billing port. */
  breakdown?: readonly FinalCostBreakdownRow[];
  /**
   * What the learner record keeps of this lesson: the target states under the lesson plan
   * id, and the learner's preferences. Stored only while
   * `LIMITS.lesson.pedagogy.learnerRecord` is true.
   */
  learnerRecord?: LearnerRecordWrite | null;
};

/** One lesson's entry in `learner_profile`, as the worker sends it at session end. */
export type LearnerRecordWrite = {
  lessonPlanId: string;
  /** The lesson's target states, as the worker's `TargetStates.to_json()` writes them. */
  targets: Record<string, unknown>;
  preferences: Record<string, unknown>;
};

/**
 * Merge one lesson's target states into the learner's record, for the session's own
 * tenant and learner (`sessions.user_id`, never a body field). The lesson plan id's entry
 * is replaced and the others kept; preferences are merged key by key. An erased session
 * writes nothing: its learner is no longer known.
 */
const UPSERT_LEARNER_PROFILE = `
  INSERT INTO learner_profile (tenant_id, student_id, targets, preferences, updated_at)
  SELECT tenant_id, user_id, jsonb_build_object($3::text, $4::jsonb), $5::jsonb, NOW()
  FROM sessions WHERE id = $1 AND tenant_id = $2 AND erased_at IS NULL
  ON CONFLICT (tenant_id, student_id) DO UPDATE SET
    targets     = learner_profile.targets || EXCLUDED.targets,
    preferences = learner_profile.preferences || EXCLUDED.preferences,
    updated_at  = NOW()
`;

/**
 * Replace the breakdown rows for one session.
 *
 * DELETE-then-INSERT rather than append, so a retried session-end write is
 * idempotent. A duplicated tape would double `metered_usd` — and because that
 * column is recomputed from these rows below, the error would then look
 * internally consistent, which is the worst kind.
 */
const DELETE_BREAKDOWN = `DELETE FROM session_cost_breakdown WHERE session_id = $1`;

const INSERT_BREAKDOWN = `
  INSERT INTO session_cost_breakdown (
    id, session_id, meter, provider, model, units, unit_type, metered_usd,
    input_tokens,cached_input_tokens,output_tokens,rate_version,pricing_status
  )
  VALUES ($1, $2, $3, $4, $5, $6, $7, $8,$9,$10,$11,$12,$13)
`;

/**
 * Close the session row.
 *
 * `metered_usd` is not passed in: it is SELECTed back out of the rows that were
 * just written. BP13 section 3.4 reconciles the admin export by summing the
 * breakdown and comparing it to `sessions.metered_usd`, so computing one from
 * the other makes that check an identity instead of an assertion that can drift.
 *
 * `COALESCE(..., 0)` keeps a session with no metered calls at zero rather than
 * NULL — the column is NOT NULL.
 */
const FINALIZE_SESSION = `
  UPDATE sessions SET
    ended_at          = $3,
    end_reason        = $4,
    duration_seconds  = $5,
    cursor_unit_id    = $6,
    cursor_step_id    = $7,
    cursor_checkpoint = $8,
    units_completed   = $9,
    cap_usd           = $10,
    cap_hit           = $11,
    summary           = COALESCE($12, summary),
    notes_snapshot_path = COALESCE($13, notes_snapshot_path),
    latency           = COALESCE($14::jsonb, latency),
    metered_usd       = (
      SELECT CASE WHEN COUNT(*) FILTER (WHERE pricing_status='unpriced')>0 THEN NULL ELSE COALESCE(SUM(metered_usd), 0) END
      FROM session_cost_breakdown
      WHERE session_id = $1
    ),
    pricing_status = CASE WHEN EXISTS(SELECT 1 FROM session_cost_breakdown WHERE session_id=$1 AND pricing_status='unpriced') THEN 'unpriced' ELSE 'priced' END,
    updated_at        = NOW()
  WHERE id = $1 AND tenant_id = $2
`;

/**
 * Write the final cursor and the cost breakdown for a session that has ended.
 *
 * Both halves land in ONE transaction (`withTransaction`), because a session
 * whose `metered_usd` was recomputed from rows that did not commit is a billing
 * artefact that lies.
 *
 * @returns true if the session row was updated. false if the database is
 *          unconfigured, the tenant/session pair matched no row, or the write
 *          failed. Never throws — same trade as `insertSessionRecord`, and for
 *          the same reason: the session is already over and the student has
 *          left, so the only thing a throw here can break is the caller.
 */
export async function finalizeSessionRecord(record: FinalSessionRecord): Promise<boolean> {
  if (!isDatabaseConfigured()) {
    return false;
  }
  if (!record.tenantId) {
    // Fail closed on the isolation boundary. An UPDATE with no tenant filter is
    // not a degraded write, it is a different statement.
    console.error(
      `[db] REFUSING to finalize sessionId=${record.sessionId} with no tenantId. ` +
        "The tenant must come from the JWT `org` claim (P-R02); this row is not written.",
    );
    return false;
  }
  try {
    const updated = await withTransaction(async (client) => {
      // Check tenant and fence old workers BEFORE replacing any existing meter rows.
      const authorized = await client.query("SELECT id FROM sessions WHERE id=$1 AND tenant_id=$2 FOR UPDATE",[record.sessionId,record.tenantId]);
      if (!authorized.rows.length) return 0;
      const binding = await client.query("SELECT session_id FROM session_materials WHERE session_id=$1 AND tenant_id=$2",[record.sessionId,record.tenantId]);
      if (binding.rows.length) {
        const owner = await client.query("SELECT worker_id,lease_generation FROM session_checkpoints WHERE session_id=$1 AND tenant_id=$2 AND lease_expires_at>clock_timestamp() FOR UPDATE",[record.sessionId,record.tenantId]);
        if (!record.workerId || owner.rows[0]?.worker_id !== record.workerId || owner.rows[0]?.lease_generation !== record.leaseGeneration) return 0;
      }
      await client.query(DELETE_BREAKDOWN, [record.sessionId]);
      for (const row of record.breakdown ?? []) {
        await client.query(INSERT_BREAKDOWN, [
          randomUUID(),
          record.sessionId,
          row.meter,
          row.provider ?? null,
          row.model ?? null,
          row.units,
          row.unitType,
          row.meteredUsd,
          row.inputTokens ?? null,row.cachedInputTokens ?? null,row.outputTokens ?? null,row.rateVersion ?? null,row.pricingStatus ?? "priced",
        ]);
      }
      const result = await client.query(FINALIZE_SESSION, [
        record.sessionId,
        record.tenantId,
        record.endedAt ?? new Date(),
        record.endReason,
        record.durationSeconds ?? null,
        record.cursorUnitId ?? null,
        record.cursorStepId ?? null,
        record.cursorCheckpoint ?? null,
        record.unitsCompleted ?? null,
        record.capUsd ?? null,
        record.capHit ?? null,
        record.summary ?? null,
        record.notesSnapshotPath ?? null,
        record.latency ? JSON.stringify(record.latency) : null,
      ]);
      const learner = record.learnerRecord;
      if (LIMITS.lesson.pedagogy.learnerRecord && learner && (result.rowCount ?? 0) > 0) {
        await client.query(UPSERT_LEARNER_PROFILE, [
          record.sessionId,
          record.tenantId,
          learner.lessonPlanId,
          JSON.stringify(learner.targets),
          JSON.stringify(learner.preferences),
        ]);
      }
      return result.rowCount ?? 0;
    });
    if (updated === undefined) {
      return false;
    }
    if (updated === 0) {
      // The transaction committed and changed nothing: either the session id is
      // unknown or it belongs to another tenant. Both are worth a line.
      console.error(
        `[db] finalize matched no session row for sessionId=${record.sessionId} ` +
          `tenantId=${record.tenantId}. The final cursor was NOT recorded.`,
      );
      return false;
    }
    return true;
  } catch (err) {
    console.error(
      `[db] FAILED to finalize session record for sessionId=${record.sessionId} ` +
        `tenantId=${record.tenantId}. The final cursor and cost breakdown are lost. ` +
        `Cause: ${err instanceof Error ? err.message : String(err)}`,
    );
    return false;
  }
}

/**
 * Sum a breakdown the way `finalizeSessionRecord`'s SQL does.
 *
 * Exported so the invariant "the rows sum to `metered_usd`" (W2-T19, BP13
 * section 3.4) can be checked without a database — and so nobody writes a
 * second, subtly different summation somewhere else.
 *
 * Rounded to the six decimal places of `DECIMAL(10, 6)`. The worker already
 * rounds each row to that precision (it accumulates whole micro-dollars), so
 * this only removes IEEE-754 dust from the addition itself.
 */
export function sumBreakdownUsd(rows: readonly FinalCostBreakdownRow[]): number | null {
  if (rows.some(row => row.meteredUsd === null || row.pricingStatus === "unpriced")) return null;
  const total = rows.reduce((carry, row) => carry + row.meteredUsd!, 0);
  return Math.round(total * 1_000_000) / 1_000_000;
}

/* -------------------------------------------------------------------------- */
/* INTEGRATION POINT (W2-T08): how the worker's record reaches this module     */
/* -------------------------------------------------------------------------- */
/* -------------------------------------------------------------------------- */
/* INTEGRATION POINT (W1-T17): the writers this schema still needs             */
/* -------------------------------------------------------------------------- */
/*
 * `migrations/0001_session_records.sql` creates four tables. Three are written
 * from here now; the last arrives with the feature that owns it:
 *
 *   session_cost_breakdown  — one row per billable provider call, written by
 *                             `finalizeSessionRecord` from the worker callback.
 *
 *   sessions (UPDATE)       — ended_at, end_reason, duration_seconds, cursor_*,
 *                             summary, notes_snapshot_path: done above.
 *
 *   tenant_cost_settings    — read in Week 5 by the admin cost-settings UI. No
 *                             row means "use the defaults in
 *                             packages/contracts/limits.json → cost". Created in
 *                             the same migration on purpose (allocation.md I3).
 *
 * Every one of them must keep `tenant_id` sourced from the JWT `org` claim, and
 * every admin read must filter on it. That is the isolation boundary.
 */

/** What the notes need of a session's record: who it belongs to and whether it has ended. */
export async function readSessionForNotes(
  sessionId: string,
  tenantId: string,
): Promise<{ userId: string; startedAt: Date; endedAt: Date | null; summary: string | null } | null> {
  const result = await query<{ user_id: string; started_at: Date; ended_at: Date | null; summary: string | null }>(
    "SELECT user_id, started_at, ended_at, summary FROM sessions WHERE id=$1 AND tenant_id=$2",
    [sessionId, tenantId],
  );
  if (!result) throw new Error("session persistence unavailable");
  const row = result[0];
  return row ? { userId: row.user_id, startedAt: row.started_at, endedAt: row.ended_at, summary: row.summary } : null;
}
