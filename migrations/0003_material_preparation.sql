-- Central, tenant-scoped lesson preparation. Jobs never contain learner context.
CREATE TABLE material_preparation_jobs (
  id uuid PRIMARY KEY,
  tenant_id text NOT NULL,
  request_id text NOT NULL,
  source_sha256 char(64) NOT NULL,
  request_json jsonb NOT NULL,
  status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','processing','needs_review','ready','failed')),
  lease_owner text,
  lease_generation integer NOT NULL DEFAULT 0,
  lease_expires_at timestamptz,
  attempt_count integer NOT NULL DEFAULT 0,
  result_json jsonb,
  error_code text,
  created_at timestamptz NOT NULL DEFAULT now(),
  updated_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(tenant_id, request_id),
  UNIQUE(tenant_id, source_sha256)
);
CREATE INDEX material_jobs_claim ON material_preparation_jobs(status, lease_expires_at, created_at);

CREATE TABLE approved_materials (
  id uuid PRIMARY KEY REFERENCES material_preparation_jobs(id),
  tenant_id text NOT NULL,
  source_sha256 char(64) NOT NULL,
  candidate_sha256 char(64) NOT NULL,
  assets_sha256 char(64) NOT NULL,
  candidate_json jsonb NOT NULL,
  status text NOT NULL DEFAULT 'active' CHECK (status IN ('active','withdrawn','revoked')),
  reviewer_id text NOT NULL,
  approved_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE(tenant_id, source_sha256)
);
CREATE TABLE material_reviews (
  id uuid PRIMARY KEY,
  material_id uuid NOT NULL REFERENCES material_preparation_jobs(id),
  tenant_id text NOT NULL,
  reviewer_id text NOT NULL,
  decision text NOT NULL,
  note text,
  candidate_sha256 char(64) NOT NULL,
  assets_sha256 char(64) NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE session_materials (
  session_id uuid PRIMARY KEY REFERENCES session_context(session_id),
  tenant_id text NOT NULL,
  material_id uuid NOT NULL REFERENCES approved_materials(id),
  candidate_sha256 char(64) NOT NULL
);
CREATE TABLE session_entry_tickets (
  token_sha256 char(64) PRIMARY KEY,
  session_id uuid NOT NULL REFERENCES session_context(session_id),
  tenant_id text NOT NULL,
  student_id text NOT NULL,
  expires_at timestamptz NOT NULL,
  consumed_at timestamptz
);

-- A checkpoint and its ownership lease are separate from room membership.
CREATE TABLE session_checkpoints (
  session_id uuid PRIMARY KEY REFERENCES session_context(session_id),
  tenant_id text NOT NULL,
  revision integer NOT NULL DEFAULT 0,
  worker_id text,
  lease_generation integer NOT NULL DEFAULT 0,
  lease_expires_at timestamptz,
  first_joined_at timestamptz,
  deadline_at timestamptz,
  checkpoint jsonb,
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE session_checkpoint_operations (
  session_id uuid NOT NULL REFERENCES session_checkpoints(session_id),
  operation_id uuid NOT NULL,
  request_sha256 char(64) NOT NULL,
  response_json jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(session_id, operation_id)
);
CREATE TABLE session_dispatches (
  session_id uuid PRIMARY KEY REFERENCES session_context(session_id),
  tenant_id text NOT NULL,
  attempts integer NOT NULL DEFAULT 0,
  status text NOT NULL DEFAULT 'pending',
  lease_generation integer NOT NULL DEFAULT 0,
  lease_expires_at timestamptz,
  updated_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE session_cost_breakdown ALTER COLUMN metered_usd DROP NOT NULL;
ALTER TABLE session_cost_breakdown ADD COLUMN input_tokens bigint;
ALTER TABLE session_cost_breakdown ADD COLUMN cached_input_tokens bigint;
ALTER TABLE session_cost_breakdown ADD COLUMN output_tokens bigint;
ALTER TABLE session_cost_breakdown ADD COLUMN rate_version text;
ALTER TABLE session_cost_breakdown ADD COLUMN pricing_status text NOT NULL DEFAULT 'priced';
ALTER TABLE sessions ALTER COLUMN metered_usd DROP NOT NULL;
ALTER TABLE sessions ADD COLUMN pricing_status text NOT NULL DEFAULT 'priced';
