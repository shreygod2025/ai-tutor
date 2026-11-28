CREATE TABLE material_preparation_retries (
  id uuid PRIMARY KEY,
  material_id uuid NOT NULL REFERENCES material_preparation_jobs(id),
  tenant_id text NOT NULL,
  requester_id text NOT NULL,
  reason text NOT NULL,
  previous_generation integer NOT NULL,
  previous_error_code text,
  previous_result_json jsonb,
  created_at timestamptz NOT NULL DEFAULT now()
);
