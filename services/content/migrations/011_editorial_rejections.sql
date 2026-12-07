-- migrate:up
SET LOCAL search_path = public;
ALTER TABLE material_versions DROP CONSTRAINT material_versions_status_check;
ALTER TABLE material_versions ADD COLUMN rejection_reason text NOT NULL DEFAULT '',
    ADD CONSTRAINT material_versions_status_check
        CHECK (status IN ('draft','under_review','approved','published','archived','rejected')),
    ADD CONSTRAINT material_rejection_reason CHECK (
        (status = 'rejected') = (rejection_reason <> '')
        AND length(rejection_reason) <= 2000
        AND (status <> 'rejected' OR
            (btrim(rejection_reason) <> '' AND reviewer_id IS NOT NULL AND reviewed_at IS NOT NULL))
    );

-- migrate:down
SET LOCAL search_path = public;
-- Revisions are immutable. Never discard rejection history to fit an older schema.
DO $$ BEGIN
    IF EXISTS (SELECT 1 FROM material_versions WHERE status = 'rejected') THEN
        RAISE EXCEPTION 'Cannot downgrade Content with rejected revision history';
    END IF;
END $$;
ALTER TABLE material_versions DROP CONSTRAINT material_rejection_reason,
    DROP CONSTRAINT material_versions_status_check,
    DROP COLUMN rejection_reason;
ALTER TABLE material_versions ADD CONSTRAINT material_versions_status_check
    CHECK (status IN ('draft','under_review','approved','published','archived'));
