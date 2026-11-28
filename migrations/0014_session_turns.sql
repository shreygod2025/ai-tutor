-- The turn journal: every learner and tutor turn of a session, in full, in the order it
-- happened. It is the one record the lesson's memory and an operator read: what the
-- learner said, typed or tapped, what the tutor generated and what of it was heard, and
-- what code decided for the turn (the beat, the part, the verdict and the action).
--
-- Written only by the tutor worker, through POST /api/internal/session/{sessionId}/turns,
-- in batches it may send again: (session_id, turn_id, seq) is the key, and a row that is
-- already there is kept as it is. Rows are never changed (the trigger below refuses an
-- UPDATE); they go only with the session's learner data, on an erasure request or by the
-- retention sweep (apps/web/lib/privacy/erase.ts), which delete by session.
--
-- The learner's words are personal data: they are kept with the session and erased with it,
-- like the checkpoint that holds the lesson's memory.
--
-- scripts/migrate.mjs runs this in its own transaction with lock_timeout set (SET LOCAL) to
-- LIMITS.database.migrationLockTimeoutSeconds. The foreign key to sessions takes a lock that
-- waits for every write to sessions in flight and holds new ones behind it: it is waited for
-- that long at most, and then nothing of this is applied until the next run.
CREATE TABLE IF NOT EXISTS session_turns (
  session_id  uuid        NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  tenant_id   text        NOT NULL,
  -- The worker's turn identity; a replacement worker numbers from a later range.
  turn_id     bigint      NOT NULL CHECK (turn_id >= 0),
  -- The row's place within its turn: the learner's words, then the tutor's answer.
  seq         integer     NOT NULL CHECK (seq >= 0),
  -- When the worker accepted the learner's words or the tutor's turn ended.
  at          timestamptz NOT NULL,
  role        text        NOT NULL,   -- LIMITS.enums.turnRole
  kind        text        NOT NULL,   -- LIMITS.enums.learnerTurnKind or tutorTurnKind
  -- The whole text, never clipped: the learner's words, or the tutor's turn as generated
  -- (with its board markers) or as scripted.
  text        text        NOT NULL,
  -- A tutor turn: the words the learner heard, which a cut turn ends early.
  heard       text,
  -- A learner turn: said aloud (not typed or tapped). A tutor turn: it reached the voice.
  spoken      boolean,
  -- A tutor turn the learner cut off, or a pause stopped.
  interrupted boolean,
  beat        text,     -- the engine's beat kind for the turn
  target_id   text,     -- the part of the lesson it was on
  stage       text,     -- the engine's stage, or a task's phase
  verdict     text,     -- the accepted assessment's verdict, when the turn was assessed
  action      text,     -- the teaching action code selected for it
  -- What the worker measured for the turn, in milliseconds (queue wait, decided to heard, ...).
  latency_ms  jsonb,
  created_at  timestamptz NOT NULL DEFAULT clock_timestamp(),
  PRIMARY KEY (session_id, turn_id, seq)
);

-- An operator reads a tenant's recent turns across sessions.
CREATE INDEX IF NOT EXISTS idx_session_turns_tenant_at ON session_turns (tenant_id, at DESC);

CREATE OR REPLACE FUNCTION session_turns_append_only() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'session_turns is append-only' USING ERRCODE = 'restrict_violation';
END;
$$ LANGUAGE plpgsql;

DROP TRIGGER IF EXISTS session_turns_append_only ON session_turns;
CREATE TRIGGER session_turns_append_only BEFORE UPDATE ON session_turns
  FOR EACH ROW EXECUTE FUNCTION session_turns_append_only();
