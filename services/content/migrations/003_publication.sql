-- migrate:up
SET LOCAL search_path = public;
ALTER TABLE materials ADD COLUMN editorial_code text, ADD COLUMN current_version bigint,
    ADD COLUMN deleted_at timestamptz;
UPDATE materials SET editorial_code=slug;
ALTER TABLE materials ALTER COLUMN editorial_code SET NOT NULL,
    ADD UNIQUE(editorial_code), ADD CHECK(current_version > 0);

ALTER TABLE material_versions ADD COLUMN slug text,
    ADD COLUMN snapshot bytea,
    ADD COLUMN updated_at timestamptz NOT NULL DEFAULT now(),
    ADD COLUMN published_at timestamptz;
UPDATE material_versions v SET slug=m.slug FROM materials m WHERE m.id=v.material_id;
ALTER TABLE material_versions ALTER COLUMN slug SET NOT NULL;
-- Existing rows have no complete Protobuf snapshot or known publication date.
-- Preserve them as historical records; every new revision must have a snapshot.
ALTER TABLE material_versions ADD CONSTRAINT revision_snapshot_required CHECK(snapshot IS NOT NULL) NOT VALID,
    ADD CONSTRAINT revision_publication_date CHECK(status <> 'published' OR published_at IS NOT NULL) NOT VALID;
UPDATE materials m SET current_version=(SELECT max(version) FROM material_versions v WHERE v.material_id=m.id);
ALTER TABLE materials ADD CONSTRAINT material_current_revision
    FOREIGN KEY(id,current_version) REFERENCES material_versions(material_id,version) DEFERRABLE INITIALLY DEFERRED;
-- Multiple historical revisions may have been published. Only the pointer is current.
DROP INDEX one_public_version;
CREATE INDEX material_current_publication ON material_versions(published_at DESC,material_id) WHERE status='published';

CREATE TABLE material_slug_history (
    slug text PRIMARY KEY,
    material_id uuid_v7 NOT NULL REFERENCES materials
);
INSERT INTO material_slug_history SELECT slug,id FROM materials;
ALTER TABLE material_sources ADD COLUMN ordinal integer;
WITH positions AS (
    SELECT id,row_number() OVER(PARTITION BY version_id ORDER BY id)-1 AS n FROM material_sources
) UPDATE material_sources s SET ordinal=p.n FROM positions p WHERE p.id=s.id;
ALTER TABLE material_sources ALTER COLUMN ordinal SET NOT NULL,
    ADD CHECK(ordinal >= 0), ADD UNIQUE(version_id,ordinal);

ALTER TABLE inbox_messages ADD COLUMN fingerprint bytea;
CREATE INDEX content_inbox_operation ON inbox_messages(operation_id);
CREATE TABLE content_operations (
    operation_id uuid_v7 PRIMARY KEY,
    command_id uuid_v7 NOT NULL REFERENCES inbox_messages(message_id) DEFERRABLE INITIALLY DEFERRED,
    subject_id uuid_v7 NOT NULL,
    fingerprint bytea NOT NULL,
    response bytea NOT NULL,
    created_at timestamptz NOT NULL,
    updated_at timestamptz NOT NULL
);
-- The application appends revisions and receipts; it never rewrites history.
REVOKE UPDATE,DELETE ON material_versions,material_sources,material_slug_history,
    content_operations,inbox_messages FROM mis_content_app;

-- migrate:down
SET LOCAL search_path = public;
-- Stop if new history cannot fit the old one-public-version schema. Never
-- discard or rewrite published historical revisions to make a downgrade pass.
CREATE UNIQUE INDEX one_public_version ON material_versions(material_id) WHERE status='published';
DROP INDEX material_current_publication;
DROP TABLE content_operations;
DROP INDEX content_inbox_operation;
ALTER TABLE inbox_messages DROP COLUMN fingerprint;
ALTER TABLE material_sources DROP CONSTRAINT material_sources_version_id_ordinal_key,
    DROP COLUMN ordinal;
DROP TABLE material_slug_history;
ALTER TABLE materials DROP CONSTRAINT material_current_revision;
ALTER TABLE material_versions DROP CONSTRAINT revision_snapshot_required,
    DROP CONSTRAINT revision_publication_date,
    DROP COLUMN slug,DROP COLUMN snapshot,DROP COLUMN updated_at,DROP COLUMN published_at;
ALTER TABLE materials DROP COLUMN editorial_code,DROP COLUMN current_version,DROP COLUMN deleted_at;
GRANT UPDATE,DELETE ON material_versions,material_sources,inbox_messages TO mis_content_app;
