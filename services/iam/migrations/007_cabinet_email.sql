-- migrate:up
SET LOCAL search_path = public;
-- Historical command receipts retain only digests, never readable addresses.
CREATE TABLE cabinet_email_receipts (
    subject_id uuid_v7 NOT NULL,
    operation_id uuid_v7 NOT NULL,
    command_id uuid_v7 NOT NULL,
    session_id uuid_v7 NOT NULL,
    issued_at timestamptz NOT NULL,
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint)=32),
    email_hmac bytea NOT NULL CHECK (octet_length(email_hmac)=32),
    resource_type text NOT NULL,
    resource_id uuid_v7 NOT NULL,
    action text NOT NULL,
    error_code text NOT NULL CHECK (error_code IN ('','ACCESS_DENIED','EMAIL_ALREADY_EXISTS')),
    created_at timestamptz NOT NULL,
    PRIMARY KEY (subject_id,operation_id),
    UNIQUE (subject_id,command_id)
);
REVOKE UPDATE,DELETE ON cabinet_email_receipts FROM mis_iam_app;

-- migrate:down
SET LOCAL search_path = public;
DROP TABLE cabinet_email_receipts;
