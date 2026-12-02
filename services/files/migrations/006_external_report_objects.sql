-- migrate:up
SET LOCAL search_path = public;
-- Do not silently strand artifacts from the pre-release inline preview.
DO $$ BEGIN IF EXISTS (SELECT FROM report_exports WHERE pdf IS NOT NULL) THEN RAISE EXCEPTION 'Export and verify inline preview objects before migrating'; END IF; END $$;
ALTER TABLE report_exports DROP COLUMN pdf;
ALTER TABLE report_operations DROP CONSTRAINT report_operations_failure_code_check,
 ADD CHECK(failure_code IN ('ACCESS_DENIED','NOT_FOUND','DOCTOR_REPORT_REQUIRED','REPORT_TOO_LARGE'));
-- migrate:down
SET LOCAL search_path = public;
ALTER TABLE report_exports ADD COLUMN pdf bytea CHECK(octet_length(pdf) BETWEEN 1 AND 524288);
ALTER TABLE report_operations DROP CONSTRAINT report_operations_failure_code_check,
 ADD CHECK(failure_code IN ('ACCESS_DENIED','NOT_FOUND','DOCTOR_REPORT_REQUIRED'));
