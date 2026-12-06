-- migrate:up
SET LOCAL search_path = public;
ALTER TABLE principals ADD COLUMN consent_generation bigint NOT NULL DEFAULT 1
    CHECK (consent_generation > 0);

-- Older IAM instances also revoke consent by clearing consent_version.
CREATE FUNCTION advance_consent_generation() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.consent_generation := OLD.consent_generation + 1;
    RETURN NEW;
END $$;

CREATE TRIGGER principal_consent_withdrawal
    BEFORE UPDATE OF consent_version ON principals
    FOR EACH ROW WHEN (OLD.consent_version IS NOT NULL AND NEW.consent_version IS NULL)
    EXECUTE FUNCTION advance_consent_generation();

-- migrate:down
SET LOCAL search_path = public;
DROP TRIGGER principal_consent_withdrawal ON principals;
DROP FUNCTION advance_consent_generation();
ALTER TABLE principals DROP COLUMN consent_generation;
