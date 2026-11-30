-- migrate:up
SET LOCAL search_path = public;
ALTER TABLE access_audit
    ADD COLUMN command_id uuid_v7,
    ADD COLUMN operation_id uuid_v7,
    ADD CONSTRAINT audit_command_identity_pair CHECK ((command_id IS NULL) = (operation_id IS NULL));

-- migrate:down
SET LOCAL search_path = public;
ALTER TABLE access_audit DROP CONSTRAINT audit_command_identity_pair,
    DROP COLUMN operation_id, DROP COLUMN command_id;
