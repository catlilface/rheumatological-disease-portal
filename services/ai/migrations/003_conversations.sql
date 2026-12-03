-- migrate:up
SET LOCAL search_path = public;
CREATE TABLE ai_conversations (
    id uuid_v7 PRIMARY KEY,
    owner_id uuid_v7 NOT NULL,
    result_id uuid_v7 NOT NULL,
    context_version bigint NOT NULL CHECK (context_version > 0),
    snapshot jsonb NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE ai_turns (
    conversation_id uuid_v7 NOT NULL REFERENCES ai_conversations ON DELETE CASCADE,
    request_id uuid_v7 NOT NULL,
    revision bigint NOT NULL CHECK (revision > 0),
    context_version bigint NOT NULL CHECK (context_version > 0),
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    question text NOT NULL,
    answer text NOT NULL,
    safety_refusal boolean NOT NULL,
    PRIMARY KEY (conversation_id, request_id),
    UNIQUE (conversation_id, revision)
);

-- migrate:down
SET LOCAL search_path = public;
DROP TABLE ai_turns, ai_conversations;
