-- A checkpoint operation's receipt keeps what an idempotent retry needs (the revision, the
-- worker and its lease generation, the first-join time and the deadline, whether the
-- session ended, a claim's previous opening), never the checkpoint: the session's
-- checkpoint row holds that. Receipts that carry one are slimmed; a slim receipt is left as
-- it is, so applying this again changes nothing.
--
-- scripts/migrate.mjs runs this in its own transaction with lock_timeout set (SET LOCAL) to
-- LIMITS.database.migrationLockTimeoutSeconds: a receipt row a live checkpoint write holds is
-- waited for that long at most, and then nothing of this is applied until the next run.
UPDATE session_checkpoint_operations
SET response_json = response_json - 'checkpoint'
WHERE response_json ? 'checkpoint';
