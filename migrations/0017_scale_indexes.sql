-- Two indexes the hot queries' plans need once a year of sessions is kept.
--
-- scripts/migrate.mjs runs this in its own transaction with lock_timeout set (SET LOCAL) to
-- LIMITS.database.migrationLockTimeoutSeconds. Building an index holds writes to its table
-- for as long as the build takes: milliseconds at production's size today. A database that
-- has grown large builds them first with CREATE INDEX CONCURRENTLY, by hand, under these
-- names; this file then finds them and changes nothing.
--
-- The retention sweep deletes checkpoint receipts older than
-- LIMITS.materials.checkpoint.idempotencyRetentionSeconds (apps/web/lib/privacy/erase.ts).
-- Without this it reads the whole receipts table on every call.
CREATE INDEX IF NOT EXISTS idx_checkpoint_operations_created
  ON session_checkpoint_operations (created_at);

-- Every lesson claim copies the shared plan into the sessions of that lesson version that
-- have a checkpoint and no pinned copy yet (apps/web/lib/lessons/repository.ts, claimLesson).
-- Only those rows are indexed: a session's copy is pinned when its worker first claims the
-- lesson, so the index holds the sessions still starting and never grows with the table.
CREATE INDEX IF NOT EXISTS idx_session_lessons_unpinned
  ON session_lessons (tenant_id, lesson_id, version) WHERE compiled_lesson IS NULL;
