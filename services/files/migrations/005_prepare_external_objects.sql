-- migrate:up
SET LOCAL search_path = public;
-- Offline upgrade of the inline preview: NULL is set only after read-back verification.
ALTER TABLE report_exports ALTER COLUMN pdf DROP NOT NULL;
-- migrate:down
SET LOCAL search_path = public;
ALTER TABLE report_exports ALTER COLUMN pdf SET NOT NULL;
