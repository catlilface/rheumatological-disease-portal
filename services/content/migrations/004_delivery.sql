-- migrate:up
SET LOCAL search_path = public;
ALTER TABLE outbox_events ADD COLUMN quarantined_at timestamptz, ADD COLUMN publish_error text,
    ADD CONSTRAINT content_event_quarantine CHECK (
        (quarantined_at IS NULL AND publish_error IS NULL)
        OR (quarantined_at IS NOT NULL AND publish_error IS NOT NULL AND published_at IS NULL));
CREATE UNIQUE INDEX content_one_revision_event ON outbox_events(source,entity_type,entity_id,entity_version);
CREATE TABLE content_dead_letters (
    event_id uuid_v7 PRIMARY KEY DEFAULT uuidv7(),
    source_topic text NOT NULL,
    source_partition integer NOT NULL CHECK(source_partition >= 0),
    source_offset bigint NOT NULL CHECK(source_offset >= 0),
    code text NOT NULL,
    operation_id uuid_v7,
    occurred_at timestamptz NOT NULL DEFAULT now(),
    published_at timestamptz,
    quarantined_at timestamptz,
    publish_error text,
    UNIQUE(source_topic,source_partition,source_offset),
    CHECK ((quarantined_at IS NULL AND publish_error IS NULL)
        OR (quarantined_at IS NOT NULL AND publish_error IS NOT NULL AND published_at IS NULL))
);

-- migrate:down
SET LOCAL search_path = public;
DROP TABLE content_dead_letters;
DROP INDEX content_one_revision_event;
ALTER TABLE outbox_events DROP CONSTRAINT content_event_quarantine,
    DROP COLUMN publish_error,DROP COLUMN quarantined_at;
