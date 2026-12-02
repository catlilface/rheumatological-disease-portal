-- migrate:up
SET LOCAL search_path = public;
ALTER TABLE stored_files ADD COLUMN doctor boolean NOT NULL DEFAULT false,
 ALTER COLUMN source_result_id DROP NOT NULL, ALTER COLUMN source_result_version DROP NOT NULL,
 ADD CHECK ((source_result_id IS NULL) = (source_result_version IS NULL)),
 ADD CHECK (doctor OR source_result_id IS NOT NULL);
CREATE TABLE report_exports (
 file_id uuid_v7 PRIMARY KEY REFERENCES stored_files ON DELETE CASCADE,
 specification jsonb NOT NULL,
 pdf bytea NOT NULL CHECK(octet_length(pdf) BETWEEN 1 AND 524288)
);
CREATE TABLE report_doctor_shares (
 id uuid_v7 PRIMARY KEY, file_id uuid_v7 NOT NULL REFERENCES report_exports ON DELETE CASCADE,
 origin text NOT NULL, issued_at timestamptz NOT NULL, expires_at timestamptz NOT NULL CHECK(expires_at > issued_at), revoked_at timestamptz
);
CREATE TABLE report_operations (
 id uuid_v7 PRIMARY KEY, command_id uuid_v7 NOT NULL UNIQUE, owner_id uuid_v7 NOT NULL,
 doctor boolean NOT NULL, action text NOT NULL, resource_id uuid_v7 NOT NULL, failure_code text CHECK(failure_code IN ('ACCESS_DENIED','NOT_FOUND','DOCTOR_REPORT_REQUIRED')),
 created_at timestamptz NOT NULL DEFAULT now()
);
-- migrate:down
SET LOCAL search_path = public;
DELETE FROM stored_files WHERE id IN (SELECT file_id FROM report_exports);
DROP TABLE report_doctor_shares, report_exports, report_operations;
ALTER TABLE stored_files DROP COLUMN doctor, ALTER COLUMN source_result_id SET NOT NULL, ALTER COLUMN source_result_version SET NOT NULL;
