-- migrate:up
SET LOCAL search_path = public;

-- Earlier MIS-77 test databases used migration 009 for the deletion audit.
-- In that case dbmate skips main's 009, so apply its constraint here.
DO $$
BEGIN
    IF to_regclass('community_moderation_actions') IS NOT NULL THEN
        ALTER TABLE community_cases DROP CONSTRAINT community_cases_check,
            ADD CONSTRAINT community_cases_check CHECK (
                (decision IS NULL) = (decided_by IS NULL) AND
                (decision IS NULL) = (decided_at IS NULL) AND
                (decision IS NOT NULL OR decision_reason IS NULL)
            );
    END IF;
END;
$$;

CREATE TABLE IF NOT EXISTS community_moderation_actions (
    operation_id uuid PRIMARY KEY,
    command_id uuid NOT NULL UNIQUE,
    message_id uuid NOT NULL REFERENCES community_messages(id),
    actor_id uuid NOT NULL,
    action text NOT NULL CHECK (action IN ('deleteTopic','deletePost')),
    reason text NOT NULL CHECK (length(reason) BETWEEN 1 AND 500),
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
REVOKE UPDATE, DELETE ON community_moderation_actions FROM mis_content_app;

-- migrate:down
SET LOCAL search_path = public;
DROP TABLE community_moderation_actions;
