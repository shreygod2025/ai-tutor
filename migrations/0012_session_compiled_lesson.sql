-- A session keeps the exact prepared artifact even when its PDF is recompiled.
-- This is approved lesson content, not a learner profile. Session erasure already
-- removes session_lessons and therefore removes this copy as well.
ALTER TABLE session_lessons ADD COLUMN IF NOT EXISTS compiled_lesson jsonb;

-- Checkpoints from the previous worker build refer to this complete plan's digest.
UPDATE session_lessons s SET compiled_lesson=to_jsonb(l)
FROM lessons l
WHERE s.tenant_id=l.tenant_id AND s.lesson_id=l.lesson_id AND s.version=l.version
  AND s.compiled_lesson IS NULL AND l.status='ready' AND l.blueprint IS NOT NULL
  AND EXISTS (
    SELECT 1 FROM session_checkpoints c
    WHERE c.session_id=s.session_id AND c.tenant_id=s.tenant_id AND c.checkpoint IS NOT NULL
  );
