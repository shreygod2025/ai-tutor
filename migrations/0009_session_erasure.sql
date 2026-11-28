-- When a session's learner data was erased: on request, or by the retention sweep. An erased
-- session keeps its timing, cost and latency; its learner, summary, launch context,
-- checkpoint and uploads are gone.
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS erased_at timestamptz;
-- The retention sweep reads the oldest sessions that still hold learner data.
CREATE INDEX IF NOT EXISTS idx_sessions_unerased ON sessions (started_at) WHERE erased_at IS NULL;
