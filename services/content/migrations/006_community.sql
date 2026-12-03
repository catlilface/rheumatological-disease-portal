-- migrate:up
SET LOCAL search_path = public;
CREATE TABLE community_authors (
    subject_id uuid PRIMARY KEY,
    alias uuid NOT NULL UNIQUE DEFAULT gen_random_uuid()
);
CREATE TABLE community_messages (
    id uuid PRIMARY KEY,
    parent uuid REFERENCES community_messages(id),
    author uuid NOT NULL REFERENCES community_authors(subject_id),
    title text CHECK (length(title) BETWEEN 1 AND 160),
    body text NOT NULL CHECK (length(body) BETWEEN 1 AND 4000),
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    published_at timestamptz,
    hidden boolean NOT NULL DEFAULT false,
    CHECK ((parent IS NULL) = (title IS NOT NULL))
);
CREATE INDEX community_visible ON community_messages(parent,published_at,id) WHERE published_at IS NOT NULL AND NOT hidden;
CREATE TABLE community_cases (
    id uuid PRIMARY KEY,
    message_id uuid NOT NULL REFERENCES community_messages(id),
    opened_by uuid NOT NULL,
    reason text CHECK (length(reason) BETWEEN 1 AND 500),
    decision text CHECK (decision IN ('approve','reject','hide','dismiss')),
    decided_by uuid,
    decision_reason text CHECK (length(decision_reason) BETWEEN 1 AND 500),
    decided_at timestamptz,
    CHECK ((decision IS NULL) = (decided_by IS NULL) AND (decision IS NULL) = (decision_reason IS NULL) AND (decision IS NULL) = (decided_at IS NULL))
);
CREATE INDEX community_open_cases ON community_cases(id) WHERE decision IS NULL;
CREATE TABLE community_operations (
    id uuid PRIMARY KEY,
    command_id uuid UNIQUE NOT NULL,
    subject_id uuid NOT NULL,
    outcome jsonb NOT NULL
);
-- migrate:down
SET LOCAL search_path = public;
DROP TABLE community_operations,community_cases,community_messages,community_authors;
