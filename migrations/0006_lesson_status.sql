-- The worker's word on an uploaded lesson's compile ({"state": "preparing" | "ready" | "failed",
-- "error"?: string}). "Start lesson" waits for ready; a failure is shown on the start screen.
ALTER TABLE session_context ADD COLUMN IF NOT EXISTS lesson_status jsonb;
