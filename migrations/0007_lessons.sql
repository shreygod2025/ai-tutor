-- A lesson prepared once per document version and taught to every learner from that result.
--
-- `version` is the SHA-256 of the PDF's bytes: the same bytes are the same lesson however
-- often they are published, and changed bytes are a new row. `sources` is the document's
-- text, page by page, with a `{{media:ID}}` marker where it links a recording or an image
-- and each linked file's stored copy. `blueprint` is the compiled lesson the tutor teaches.
-- A row is never updated once it is `ready`.
CREATE TABLE IF NOT EXISTS lessons (
  tenant_id        text NOT NULL,
  lesson_id        text NOT NULL,
  version          char(64) NOT NULL,
  title            text NOT NULL,
  locale           text NOT NULL,
  source_url       text,
  status           text NOT NULL DEFAULT 'preparing' CHECK (status IN ('preparing','ready','failed')),
  sources          jsonb NOT NULL,
  blueprint        jsonb,
  error            text,
  -- One worker prepares a lesson at a time; an expired lease may be taken over.
  lease_owner      text,
  lease_expires_at timestamptz,
  attempt_count    integer NOT NULL DEFAULT 0,
  created_at       timestamptz NOT NULL DEFAULT now(),
  updated_at       timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY (tenant_id, lesson_id, version)
);
-- "The lesson" for a lesson id is its most recently published version.
CREATE INDEX IF NOT EXISTS lessons_latest ON lessons (tenant_id, lesson_id, created_at DESC);

-- The version a session was started on. It never changes for that session, so a learner
-- mid-lesson finishes on the document they began with.
CREATE TABLE IF NOT EXISTS session_lessons (
  session_id uuid PRIMARY KEY,
  tenant_id  text NOT NULL,
  lesson_id  text NOT NULL,
  version    char(64) NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
