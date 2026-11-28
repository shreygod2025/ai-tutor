-- How fast the tutor answered in a session: the voice loop and its stages, as percentiles in
-- milliseconds, written once by the worker's end record. NULL for a session that ended
-- before any reply to the learner was measured.
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS latency jsonb;
