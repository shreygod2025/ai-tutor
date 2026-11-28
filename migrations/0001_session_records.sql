-- ---------------------------------------------------------------------------
-- 0001_session_records.sql — session records, cost breakdown, judgements,
--                            tenant cost settings.
--
-- Source of truth: .architecture_blueprint/13_admin_cost_and_session_records.md
--                  section 2.1 ("Postgres schema").
--
-- NOTE ON THE CITATION: docs/contributing/tasks/requirements.md and docs/contributing/tasks/allocation.md
-- both point at "BP13 section 3" for these tables. Section 3 is "Metered cost
-- computation"; the DDL is at section 2.1. This file follows the actual SQL.
--
-- WHY ALL FOUR TABLES IN ONE MIGRATION, when `tenant_cost_settings` is not read
-- until Week 5 (docs/contributing/tasks/allocation.md item I3): they are one schema. Four
-- migrations for one schema means four chances for the ordering to be wrong on a
-- fresh database and four files to reason about when the admin export is built.
-- The cost of shipping an unread table early is one CREATE TABLE.
--
-- This is the first consumer of the `postgres` service in docker-compose.yml
-- (postgres:16-alpine, user/password/db all "tutor", port 5432).
--
-- Apply:
--   docker compose up -d postgres
--   psql postgresql://tutor:tutor@127.0.0.1:5432/tutor -f migrations/0001_session_records.sql
--
-- Idempotent: every statement is IF NOT EXISTS, so re-applying is a no-op.
-- ---------------------------------------------------------------------------

BEGIN;

-- ---------------------------------------------------------------------------
-- sessions
--
-- One row per tutor session, inserted at /api/session/initialize and updated as
-- the session runs. `tenant_id` is the JWT `org` claim and nothing else — see
-- the security note in apps/web/lib/db/sessions.ts (P-R02).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS sessions (
  id                    UUID PRIMARY KEY,
  tenant_id             VARCHAR(255) NOT NULL,
  user_id               VARCHAR(255) NOT NULL,
  host_session_id       VARCHAR(255),

  -- Launch context
  mode                  VARCHAR(20) NOT NULL,   -- 'teach' | 'doubt'
  lesson_plan_id        VARCHAR(255),
  topic_id              VARCHAR(255),
  topic_title           VARCHAR(500),
  locale                VARCHAR(10) NOT NULL,   -- 'en' | 'hi' | 'mixed'
  character_profile_id  VARCHAR(255),

  -- Timing
  started_at            TIMESTAMPTZ NOT NULL,
  ended_at              TIMESTAMPTZ,
  end_reason            VARCHAR(50),            -- 'student' | 'timeout' | 'cost_cap' | 'error'
  duration_seconds      INTEGER,

  -- Lesson progress (the barge-in cursor; a session resumes here, never at the top)
  cursor_unit_id        VARCHAR(255),
  cursor_step_id        VARCHAR(255),
  cursor_checkpoint     VARCHAR(50),            -- 'enter' | 'taught' | 'asked' | 'judged' | 'done'
  units_completed       INTEGER DEFAULT 0,

  -- Cost (metered, not estimated — ADR-018 requires it to reconcile to invoices)
  metered_usd           DECIMAL(10, 6) NOT NULL DEFAULT 0,
  cap_usd               DECIMAL(10, 4),
  cap_hit               BOOLEAN DEFAULT FALSE,

  -- Notes
  notes_snapshot_path   VARCHAR(500),
  summary               TEXT,

  -- Metadata
  created_at            TIMESTAMPTZ DEFAULT NOW(),
  updated_at            TIMESTAMPTZ DEFAULT NOW()
);

-- BP13 2.1 writes its indexes as inline `INDEX name (cols)` clauses inside
-- CREATE TABLE. That is MySQL syntax and is a hard syntax error in Postgres, so
-- they are lifted out here as CREATE INDEX. Names and column orders are BP13's.
CREATE INDEX IF NOT EXISTS idx_sessions_tenant_date ON sessions (tenant_id, started_at DESC);
CREATE INDEX IF NOT EXISTS idx_sessions_tenant_user ON sessions (tenant_id, user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_tenant_cost ON sessions (tenant_id, metered_usd DESC);

-- ---------------------------------------------------------------------------
-- session_cost_breakdown
--
-- One row per billable provider call. Summing `metered_usd` here must reproduce
-- sessions.metered_usd; that redundancy is deliberate, because the admin export
-- is reconciled against provider invoices (BP13 section 3.4).
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS session_cost_breakdown (
  id           UUID PRIMARY KEY,
  session_id   UUID NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  meter        VARCHAR(50) NOT NULL,   -- 'stt' | 'tts' | 'llm' | 'compute'
  provider     VARCHAR(100),
  model        VARCHAR(100),
  units        DECIMAL(10, 4) NOT NULL,
  unit_type    VARCHAR(20) NOT NULL,   -- 'seconds' | 'tokens' | 'chars'
  metered_usd  DECIMAL(10, 6) NOT NULL,
  created_at   TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_cost_session ON session_cost_breakdown (session_id);

-- ---------------------------------------------------------------------------
-- session_judgements
--
-- One row per judged student answer.
--
-- PRIVACY, LOAD-BEARING: `student_answer_hash` is a SHA-256 hex digest of the
-- student's answer. The raw answer is NEVER stored — there is deliberately no
-- column for it, and adding one is a privacy regression, not a feature. The hash
-- exists to detect a repeated identical answer across retries; it is not
-- reversible and is not meant to be.
--
-- `praise_allowed` is computed in code (workers/agent/src/tutor_agent/praise.py)
-- after judging, never taken from model output. This column records what the
-- code decided, so a wrongly-praised wrong answer is auditable after the fact.
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS session_judgements (
  id                   UUID PRIMARY KEY,
  session_id           UUID NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
  turn_id              VARCHAR(255) NOT NULL,
  step_id              VARCHAR(255),

  student_answer_hash  VARCHAR(64),          -- SHA-256 hex digest. NEVER raw text.
  correctness          DECIMAL(3, 2),
  relevance            DECIMAL(3, 2),
  completeness         DECIMAL(3, 2),
  action               VARCHAR(50),          -- 'accept' | 'hint' | 'retry' | 'correct'
  praise_allowed       BOOLEAN,

  created_at           TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_judgements_session ON session_judgements (session_id);

-- ---------------------------------------------------------------------------
-- tenant_cost_settings
--
-- Per-tenant spend caps. Not read until Week 5 (admin cost settings UI); created
-- now so the schema lands in one piece. Absent row means "fall back to the
-- defaults in packages/contracts/limits.json → cost".
-- ---------------------------------------------------------------------------
CREATE TABLE IF NOT EXISTS tenant_cost_settings (
  tenant_id                VARCHAR(255) PRIMARY KEY,
  max_usd_per_session      DECIMAL(10, 4),
  max_usd_per_student_day  DECIMAL(10, 4),
  updated_at               TIMESTAMPTZ DEFAULT NOW(),
  updated_by               VARCHAR(255)
);

COMMIT;
