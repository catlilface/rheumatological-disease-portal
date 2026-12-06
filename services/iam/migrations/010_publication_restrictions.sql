-- migrate:up
SET LOCAL search_path = public;
CREATE TABLE publication_restrictions (
    subject_id uuid_v7 PRIMARY KEY REFERENCES principals(id),
    reason text NOT NULL CHECK (length(reason) BETWEEN 1 AND 500),
    since timestamptz NOT NULL
);
-- Historical actions survive unbanning. No credentials are persisted.
CREATE TABLE publication_restriction_audit (
    actor_id uuid_v7 NOT NULL,
    request_id uuid NOT NULL,
    subject_id uuid_v7 NOT NULL,
    active boolean NOT NULL,
    reason text NOT NULL CHECK (length(reason) BETWEEN 1 AND 500),
    occurred_at timestamptz NOT NULL,
    fingerprint bytea NOT NULL,
    result bytea NOT NULL,
    PRIMARY KEY (actor_id, request_id)
);
REVOKE UPDATE, DELETE ON publication_restriction_audit FROM mis_iam_app;

-- migrate:down
SET LOCAL search_path = public;
DROP TABLE publication_restriction_audit, publication_restrictions;
