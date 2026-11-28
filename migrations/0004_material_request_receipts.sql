-- Every publisher request ID remains bound even when source content deduplicates.
CREATE TABLE material_registration_requests (
  tenant_id text NOT NULL,
  request_id uuid NOT NULL,
  source_sha256 char(64) NOT NULL,
  material_id uuid NOT NULL REFERENCES material_preparation_jobs(id),
  created_at timestamptz NOT NULL DEFAULT now(),
  PRIMARY KEY(tenant_id,request_id)
);
INSERT INTO material_registration_requests(tenant_id,request_id,source_sha256,material_id)
  SELECT tenant_id,request_id::uuid,source_sha256,id FROM material_preparation_jobs;
ALTER TABLE session_dispatches ADD COLUMN last_created_at timestamptz;
