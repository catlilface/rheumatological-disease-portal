-- migrate:up
SET LOCAL search_path = public;
ALTER TABLE community_cases DROP CONSTRAINT community_cases_check,
    ADD CONSTRAINT community_cases_check CHECK (
        (decision IS NULL) = (decided_by IS NULL) AND
        (decision IS NULL) = (decided_at IS NULL) AND
        (decision IS NOT NULL OR decision_reason IS NULL)
    );

-- migrate:down
SET LOCAL search_path = public;
-- Refuse rollback if decisions without a reason exist; never invent audit text.
ALTER TABLE community_cases DROP CONSTRAINT community_cases_check,
    ADD CONSTRAINT community_cases_check CHECK (
        (decision IS NULL) = (decided_by IS NULL) AND
        (decision IS NULL) = (decided_at IS NULL) AND
        (decision IS NULL) = (decision_reason IS NULL)
    );
