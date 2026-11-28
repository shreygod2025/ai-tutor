-- The per-learner record: what the tutor keeps of one learner across lessons, one row per
-- learner of a tenant. `targets` maps a lesson plan id to that lesson's target states as the
-- worker's TargetStates.to_json() writes them ({"policyVersion": ..., "targets": [...]});
-- `preferences` is what the learner chose (teach first, locale).
--
-- Written at session end (POST /api/session/{sessionId}/end) and read when the next
-- session's worker reads its launch (GET /api/session/{sessionId}/context), both only while
-- LIMITS.lesson.pedagogy.learnerRecord is true. The row is learner data: it goes when the
-- learner's data is erased, and the retention sweep removes a row not written for
-- LIMITS.privacy.retentionDays (apps/web/lib/privacy/erase.ts).
CREATE TABLE IF NOT EXISTS learner_profile (
  tenant_id   text        NOT NULL,
  student_id  text        NOT NULL,
  targets     jsonb       NOT NULL DEFAULT '{}',
  preferences jsonb       NOT NULL DEFAULT '{}',
  updated_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, student_id)
);
-- The retention sweep reads the rows written longest ago.
CREATE INDEX IF NOT EXISTS learner_profile_updated ON learner_profile (updated_at);
