-- Durable authorized curriculum. No JWT or provider credentials are stored here.
CREATE TABLE IF NOT EXISTS session_context (
  session_id uuid PRIMARY KEY,
  tenant_id text NOT NULL,
  launch_id uuid NOT NULL,
  launch_sha256 text NOT NULL,
  handoff jsonb NOT NULL,
  created_at timestamptz NOT NULL DEFAULT now(),
  UNIQUE (tenant_id, launch_id)
);
CREATE INDEX IF NOT EXISTS session_context_tenant ON session_context(tenant_id, session_id);
