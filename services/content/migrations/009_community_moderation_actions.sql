-- migrate:up
SET LOCAL search_path = public;
CREATE TABLE community_moderation_actions (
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
DROP TABLE community_moderation_actions;
