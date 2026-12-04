-- migrate:up
SET LOCAL search_path = public;
-- Registration replay proofs must survive changes to the current login email.
-- Store only the existing HMAC and salted password verifier, never plaintext.
CREATE TABLE registration_receipts (
    session_id uuid_v7 PRIMARY KEY REFERENCES auth_sessions(id) ON DELETE CASCADE,
    email_hmac bytea NOT NULL CHECK (octet_length(email_hmac)=32),
    password_hash text NOT NULL
);
-- Old schemas retained no original address after an email edit. Existing
-- sessions can only be initialized from the account's state at upgrade time.
INSERT INTO registration_receipts(session_id,email_hmac,password_hash)
    SELECT s.id,p.email_hmac,p.password_hash FROM auth_sessions s
    JOIN principals p ON p.id=s.principal_id
    WHERE s.registration_request_id IS NOT NULL;
REVOKE UPDATE,DELETE ON registration_receipts FROM mis_iam_app;

-- migrate:down
SET LOCAL search_path = public;
DROP TABLE registration_receipts;
