/**
 * The turn journal (`session_turns`, migrations/0014_session_turns.sql): every learner and
 * tutor turn of a session, in full, appended by the tutor worker.
 *
 * A batch may arrive more than once (the worker retries a post it never heard back from),
 * so a row is keyed by (session, turn id, seq) and a key already stored is left as it is.
 * A row sent again with the same words is a duplicate; one with other words under a key
 * already stored is a conflict, kept out and reported, never written over.
 */
import { LIMITS } from "@tutor/contracts";

import { query } from "./client";
import { ServiceError } from "@/lib/lessons/http";

export interface JournalTurn {
  turnId: number;
  seq: number;
  /** ISO time the worker accepted the learner's words or the tutor's turn ended. */
  at: string;
  role: string;
  kind: string;
  text: string;
  heard?: string | null;
  spoken?: boolean | null;
  interrupted?: boolean | null;
  beat?: string | null;
  targetId?: string | null;
  stage?: string | null;
  verdict?: string | null;
  action?: string | null;
  latencyMs?: Record<string, number> | null;
}

export interface Appended {
  /** Rows written now. */
  accepted: number;
  /** Rows already stored with the same role, kind and words: an earlier post of this batch. */
  duplicates: number;
  /** Keys already stored with other words: kept as stored, this row refused. */
  conflicts: { turnId: number; seq: number }[];
}

/**
 * One statement: the session must be the tenant's and not erased; every new row is
 * inserted; rows whose key exists are sorted into duplicates and conflicts against what
 * was stored before this statement.
 *
 * The session row is held FOR SHARE while the rows go in. An erasure holds it FOR UPDATE
 * before it deletes anything (lib/privacy/erase.ts), so an append either commits before the
 * erasure's delete reads the journal, or waits for the erasure and then finds the session
 * erased: no append can leave rows behind an erasure.
 */
const APPEND = `
WITH allowed AS (
  SELECT 1 FROM sessions WHERE id=$1 AND tenant_id=$2 AND erased_at IS NULL FOR SHARE
),
incoming AS (
  SELECT * FROM jsonb_to_recordset($3::jsonb) AS r(
    turn_id bigint, seq integer, at timestamptz, role text, kind text, text text, heard text,
    spoken boolean, interrupted boolean, beat text, target_id text, stage text, verdict text,
    action text, latency_ms jsonb)
),
existing AS (
  SELECT t.turn_id, t.seq, (t.role=i.role AND t.kind=i.kind AND t.text=i.text) AS same
  FROM session_turns t JOIN incoming i ON t.session_id=$1 AND t.turn_id=i.turn_id AND t.seq=i.seq
),
inserted AS (
  INSERT INTO session_turns (session_id, tenant_id, turn_id, seq, at, role, kind, text, heard,
    spoken, interrupted, beat, target_id, stage, verdict, action, latency_ms)
  SELECT $1, $2, i.turn_id, i.seq, i.at, i.role, i.kind, i.text, i.heard, i.spoken,
    i.interrupted, i.beat, i.target_id, i.stage, i.verdict, i.action, i.latency_ms
  FROM incoming i WHERE EXISTS (SELECT 1 FROM allowed)
  ON CONFLICT (session_id, turn_id, seq) DO NOTHING
  RETURNING 1
)
SELECT EXISTS (SELECT 1 FROM allowed) AS allowed,
  (SELECT count(*) FROM inserted)::int AS accepted,
  (SELECT count(*) FROM existing WHERE same)::int AS duplicates,
  COALESCE((SELECT json_agg(json_build_object('turnId', turn_id, 'seq', seq) ORDER BY turn_id, seq)
    FROM existing WHERE NOT same), '[]'::json) AS conflicts`;

function stored(turn: JournalTurn) {
  return {
    turn_id: turn.turnId,
    seq: turn.seq,
    at: turn.at,
    role: turn.role,
    kind: turn.kind,
    text: turn.text,
    heard: turn.heard ?? null,
    spoken: turn.spoken ?? null,
    interrupted: turn.interrupted ?? null,
    beat: turn.beat ?? null,
    target_id: turn.targetId ?? null,
    stage: turn.stage ?? null,
    verdict: turn.verdict ?? null,
    action: turn.action ?? null,
    latency_ms: turn.latencyMs ?? null,
  };
}

/** Append `turns` to `sessionId`'s journal. A session that is not the tenant's, or was erased, is not found. */
export async function appendTurns(
  sessionId: string,
  tenantId: string,
  turns: readonly JournalTurn[],
): Promise<Appended> {
  const rows = await query<{
    allowed: boolean;
    accepted: number;
    duplicates: number;
    conflicts: { turnId: number | string; seq: number }[];
  }>(APPEND, [sessionId, tenantId, JSON.stringify(turns.map(stored))]);
  if (!rows) throw new ServiceError("persistence_unavailable", 503);
  const [result] = rows;
  if (!result?.allowed) throw new ServiceError("session_not_found", 404);
  return {
    accepted: result.accepted,
    duplicates: result.duplicates,
    conflicts: result.conflicts.map(({ turnId, seq }) => ({ turnId: Number(turnId), seq })),
  };
}

const [LEARNER] = LIMITS.enums.turnRole;

/**
 * The learner's words in `sessionId`'s journal, each turn whole, in order: what the notes
 * quote an answer from. Empty for a session with no journal, or one erased.
 */
export async function learnerWords(sessionId: string, tenantId: string): Promise<string[]> {
  const rows = await query<{ text: string }>(
    `SELECT text FROM session_turns WHERE session_id=$1 AND tenant_id=$2 AND role=$3 ORDER BY turn_id, seq`,
    [sessionId, tenantId, LEARNER],
  );
  if (!rows) throw new ServiceError("persistence_unavailable", 503);
  return rows.map((row) => row.text);
}
