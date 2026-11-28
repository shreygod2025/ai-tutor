-- A published PDF and the plans made from it, kept apart so a better reader or compiler
-- never takes a working lesson away.
--
-- `documents`: one reading of one PDF: the tenant's topic, the SHA-256 of its bytes and
-- where those bytes are kept (`pdf_key`, null for a PDF read before bytes were kept), the
-- reader that read it, the DocumentIR and its digest, the publication report, and the
-- document's state: `draft` until a reviewer approves it (only for a tenant that signs
-- off, LIMITS.lesson.publication.signOffTenants), `approved`, or `withdrawn`.
--
-- `lesson_plans`: what a learner is taught, compiled once and never changed: the
-- blueprint, the pages it was compiled from (each linked file's `about` filled in), and
-- the compiler that made it. A trigger refuses an UPDATE.
--
-- `topic_current`: the plan a new learner of a topic is taught. It moves to a new plan
-- only once that plan is ready, so a re-read or re-plan that fails leaves the current one.
--
-- `session_lessons.plan_id`: the plan a session was started on, by reference. Every
-- session already pinned to a copy of its plan (`compiled_lesson`) is pinned to the same
-- plan by reference here; `compiled_lesson` stays readable for a rollback and nothing
-- writes it (docs/debt.md).
--
-- The two tables this changes are locked first, in the order the running release's own
-- statements lock them: `session_lessons`, then `lessons` (its claim is an
-- `UPDATE session_lessons ... FROM lessons`). Taken the other way round, a claim holding
-- `session_lessons` and waiting for `lessons` would deadlock with this migration.
LOCK TABLE session_lessons, lessons IN ACCESS EXCLUSIVE MODE;

CREATE TABLE IF NOT EXISTS documents (
  id             uuid PRIMARY KEY,
  tenant_id      text NOT NULL,
  topic_id       text NOT NULL,
  pdf_sha256     char(64) NOT NULL,
  pdf_key        text,
  reader_version text NOT NULL,
  ir             jsonb NOT NULL,
  ir_sha256      char(64) NOT NULL,
  report         jsonb NOT NULL,
  state          text NOT NULL DEFAULT 'draft' CHECK (state IN ('draft','approved','withdrawn')),
  created_at     timestamptz NOT NULL DEFAULT now(),
  updated_at     timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, topic_id, pdf_sha256, reader_version)
);

CREATE TABLE IF NOT EXISTS lesson_plans (
  id               uuid PRIMARY KEY,
  tenant_id        text NOT NULL,
  topic_id         text NOT NULL,
  version          char(64) NOT NULL,
  document_id      uuid REFERENCES documents(id),
  ir_sha256        char(64),
  compiler_version text NOT NULL,
  title            text NOT NULL,
  locale           text NOT NULL,
  sources          jsonb NOT NULL,
  blueprint        jsonb NOT NULL,
  warnings         jsonb NOT NULL DEFAULT '[]'::jsonb,
  created_at       timestamptz NOT NULL DEFAULT now()
);
-- The newest plan of a PDF version: what a session with no pin is handed.
CREATE INDEX IF NOT EXISTS lesson_plans_version ON lesson_plans (tenant_id, topic_id, version, created_at DESC);

CREATE OR REPLACE FUNCTION lesson_plans_immutable() RETURNS trigger AS $$
BEGIN
  RAISE EXCEPTION 'a lesson plan is never changed; make a new one';
END
$$ LANGUAGE plpgsql;
DROP TRIGGER IF EXISTS lesson_plans_immutable ON lesson_plans;
CREATE TRIGGER lesson_plans_immutable BEFORE UPDATE ON lesson_plans
  FOR EACH ROW EXECUTE FUNCTION lesson_plans_immutable();

CREATE TABLE IF NOT EXISTS topic_current (
  tenant_id   text NOT NULL,
  topic_id    text NOT NULL,
  document_id uuid REFERENCES documents(id),
  plan_id     uuid NOT NULL REFERENCES lesson_plans(id),
  updated_at  timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, topic_id)
);

-- The reading a version's preparation works from, the compiler it was last asked for, and
-- how many of its preparations for that compiler failed: a failed re-plan is tried again
-- while that is under LIMITS.lesson.prepare.replanAttempts.
ALTER TABLE lessons ADD COLUMN IF NOT EXISTS document_id uuid REFERENCES documents(id);
ALTER TABLE lessons ADD COLUMN IF NOT EXISTS target_compiler_version text NOT NULL DEFAULT '';
ALTER TABLE lessons ADD COLUMN IF NOT EXISTS failures integer NOT NULL DEFAULT 0;

ALTER TABLE session_lessons ADD COLUMN IF NOT EXISTS plan_id uuid REFERENCES lesson_plans(id);
-- The claim and the opening-variant lookup find a topic's sessions by lesson.
CREATE INDEX IF NOT EXISTS session_lessons_lesson ON session_lessons (tenant_id, lesson_id, version);

-- Existing plans: every distinct copy a session is pinned to, and every ready lesson's plan.
-- A copy is identified by its tenant, topic and version and by what it teaches (its
-- blueprint, pages, title and locale), so the same content under another tenant, topic or
-- version is a plan of its own and no plan is ever shared across them.
CREATE TEMP TABLE plan_seed ON COMMIT DROP AS
SELECT DISTINCT ON (tenant_id, lesson_id, version, teaching)
       gen_random_uuid() AS id, teaching, tenant_id, lesson_id, version, artifact, seeded_at
FROM (
  SELECT md5((s.compiled_lesson->'blueprint')::text || (s.compiled_lesson->'sources')::text
             || COALESCE(s.compiled_lesson->>'title','') || COALESCE(s.compiled_lesson->>'locale','')) AS teaching,
         s.tenant_id, s.lesson_id, s.version, s.compiled_lesson AS artifact, s.created_at AS seeded_at
  FROM session_lessons s
  WHERE s.plan_id IS NULL AND jsonb_typeof(s.compiled_lesson->'blueprint')='object'
  UNION ALL
  SELECT md5(l.blueprint::text || l.sources::text || l.title || l.locale),
         l.tenant_id, l.lesson_id, l.version, to_jsonb(l), l.updated_at
  FROM lessons l
  WHERE l.status='ready' AND jsonb_typeof(l.blueprint)='object'
) copies
ORDER BY tenant_id, lesson_id, version, teaching, seeded_at;

INSERT INTO lesson_plans (id, tenant_id, topic_id, version, compiler_version, title, locale, sources, blueprint, warnings, created_at)
SELECT id, tenant_id, lesson_id, version,
       COALESCE(artifact->'blueprint'->>'compilerVersion',''),
       COALESCE(artifact->>'title',''), COALESCE(artifact->>'locale','en'),
       COALESCE(artifact->'sources','[]'::jsonb), artifact->'blueprint',
       COALESCE(artifact->'blueprint'->'usage'->'mediaWarnings','[]'::jsonb), seeded_at
FROM plan_seed;

UPDATE session_lessons s SET plan_id=p.id
FROM plan_seed p
WHERE s.plan_id IS NULL AND jsonb_typeof(s.compiled_lesson->'blueprint')='object'
  AND p.tenant_id=s.tenant_id AND p.lesson_id=s.lesson_id AND p.version=s.version
  AND p.teaching=md5((s.compiled_lesson->'blueprint')::text || (s.compiled_lesson->'sources')::text
                     || COALESCE(s.compiled_lesson->>'title','') || COALESCE(s.compiled_lesson->>'locale',''));

-- A session with no copy was taught from its lesson row as it stood: pinned to that plan.
UPDATE session_lessons s SET plan_id=p.id
FROM lessons l, plan_seed p
WHERE s.plan_id IS NULL AND s.compiled_lesson IS NULL
  AND l.tenant_id=s.tenant_id AND l.lesson_id=s.lesson_id AND l.version=s.version
  AND l.status='ready' AND jsonb_typeof(l.blueprint)='object'
  AND p.tenant_id=l.tenant_id AND p.lesson_id=l.lesson_id AND p.version=l.version
  AND p.teaching=md5(l.blueprint::text || l.sources::text || l.title || l.locale);

-- Each topic's current plan: its most recently published version that is ready.
INSERT INTO topic_current (tenant_id, topic_id, plan_id)
SELECT DISTINCT ON (l.tenant_id, l.lesson_id) l.tenant_id, l.lesson_id, p.id
FROM lessons l
JOIN plan_seed p ON p.tenant_id=l.tenant_id AND p.lesson_id=l.lesson_id AND p.version=l.version
  AND p.teaching=md5(l.blueprint::text || l.sources::text || l.title || l.locale)
WHERE l.status='ready' AND jsonb_typeof(l.blueprint)='object'
ORDER BY l.tenant_id, l.lesson_id, l.created_at DESC
ON CONFLICT (tenant_id, topic_id) DO NOTHING;
