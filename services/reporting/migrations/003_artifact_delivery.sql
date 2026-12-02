-- migrate:up
SET LOCAL search_path = public;
ALTER TABLE report_jobs ADD COLUMN handoff bytea, ADD COLUMN command_id uuid_v7 UNIQUE,
 ADD COLUMN retry_at timestamptz NOT NULL DEFAULT now(), ADD COLUMN attempts integer NOT NULL DEFAULT 0,
 ADD COLUMN delivered_at timestamptz;
CREATE INDEX report_jobs_due ON report_jobs(retry_at) WHERE command_id IS NOT NULL AND delivered_at IS NULL;
ALTER TABLE report_snapshots ALTER COLUMN result_id DROP NOT NULL, ALTER COLUMN result_version DROP NOT NULL,
 ADD CHECK ((result_id IS NULL) = (result_version IS NULL));
-- migrate:down
SET LOCAL search_path = public;
ALTER TABLE report_snapshots ALTER COLUMN result_id SET NOT NULL, ALTER COLUMN result_version SET NOT NULL;
ALTER TABLE report_jobs DROP COLUMN handoff, DROP COLUMN command_id, DROP COLUMN retry_at, DROP COLUMN attempts, DROP COLUMN delivered_at;
