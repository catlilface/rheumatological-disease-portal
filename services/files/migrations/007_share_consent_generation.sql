-- migrate:up
SET LOCAL search_path = public;
-- Existing shares lack a consent generation and remain unavailable after renewal.
ALTER TABLE report_doctor_shares ADD COLUMN consent_generation bigint
    CHECK (consent_generation > 0);

-- migrate:down
SET LOCAL search_path = public;
ALTER TABLE report_doctor_shares DROP COLUMN consent_generation;
