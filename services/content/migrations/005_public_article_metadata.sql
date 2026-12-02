-- migrate:up
SET LOCAL search_path = public;

ALTER TABLE material_versions ADD COLUMN section text, ADD COLUMN reviewer_display_name text;

-- Read length-delimited fields from the snapshots written before these columns
-- existed. Offsets are zero-based, as in get_byte().
CREATE FUNCTION content_snapshot_varint(data bytea, start_at integer, OUT value bigint, OUT next_at integer)
LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE
    octet integer;
BEGIN
    value := 0;
    next_at := start_at;
    FOR i IN 0..9 LOOP
        IF next_at >= octet_length(data) THEN
            RAISE invalid_binary_representation USING MESSAGE = 'Truncated Content snapshot varint';
        END IF;
        octet := get_byte(data, next_at);
        IF i = 9 AND octet > 1 THEN
            RAISE invalid_binary_representation USING MESSAGE = 'Invalid Content snapshot varint';
        END IF;
        value := value | ((octet & 127)::bigint << (7 * i));
        next_at := next_at + 1;
        IF octet < 128 THEN
            RETURN;
        END IF;
    END LOOP;
END $$;

CREATE FUNCTION content_snapshot_field(data bytea, field_number integer, wire_type integer DEFAULT 2) RETURNS bytea
LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE
    pos integer := 0;
    data_size integer := octet_length(data);
    tag bigint;
    field_size bigint;
    value_end integer;
BEGIN
    WHILE pos < data_size LOOP
        SELECT value, next_at INTO tag, pos FROM public.content_snapshot_varint(data, pos);
        IF tag < 8 OR tag > 4294967295 THEN
            RAISE invalid_binary_representation USING MESSAGE = 'Invalid Content snapshot field number';
        END IF;
        CASE (tag & 7)
            WHEN 0 THEN
                SELECT next_at INTO value_end FROM public.content_snapshot_varint(data, pos);
                field_size := value_end - pos;
            WHEN 1 THEN field_size := 8;
            WHEN 2 THEN
                SELECT value, next_at INTO field_size, pos FROM public.content_snapshot_varint(data, pos);
            WHEN 5 THEN field_size := 4;
            ELSE RAISE invalid_binary_representation USING MESSAGE = 'Invalid Content snapshot wire type';
        END CASE;
        IF field_size < 0 OR field_size > data_size - pos THEN
            RAISE invalid_binary_representation USING MESSAGE = 'Truncated Content snapshot field';
        END IF;
        IF (tag & 7) = wire_type AND (tag >> 3) = field_number THEN
            RETURN substring(data FROM pos + 1 FOR field_size::integer);
        END IF;
        pos := pos + field_size::integer;
    END LOOP;
    RETURN NULL;
END $$;

CREATE FUNCTION content_snapshot_publication(data bytea, material_id uuid, revision bigint, reviewer_id uuid)
RETURNS TABLE (section text, reviewer_display_name text)
LANGUAGE plpgsql IMMUTABLE STRICT AS $$
DECLARE
    reference bytea;
    body bytea;
    reviewer bytea;
    snapshot_version bigint;
BEGIN
    -- Field numbers follow Article and its submessages in content.proto.
    reference := public.content_snapshot_field(data, 1);
    body := public.content_snapshot_field(data, 2);
    reviewer := public.content_snapshot_field(data, 5);
    SELECT value INTO snapshot_version
    FROM public.content_snapshot_varint(public.content_snapshot_field(reference, 2, 0), 0);
    IF convert_from(public.content_snapshot_field(reference, 1), 'UTF8') IS DISTINCT FROM material_id::text
        OR snapshot_version IS DISTINCT FROM revision
        OR public.content_snapshot_field(data, 3, 0) IS DISTINCT FROM '\x04'::bytea -- published
        OR public.content_snapshot_field(body, 7, 0) IS DISTINCT FROM '\x01'::bytea -- article
        OR public.content_snapshot_field(body, 6) IS NULL                        -- sources
        OR public.content_snapshot_field(data, 6) IS NULL                        -- published_at
        OR public.content_snapshot_field(data, 8) IS NULL                        -- reviewed_at
        OR convert_from(public.content_snapshot_field(reviewer, 1), 'UTF8') IS DISTINCT FROM reviewer_id::text THEN
        RETURN;
    END IF;
    section := coalesce(convert_from(public.content_snapshot_field(body, 10), 'UTF8'), '');
    reviewer_display_name := convert_from(public.content_snapshot_field(reviewer, 2), 'UTF8');
    RETURN NEXT;
EXCEPTION WHEN invalid_binary_representation OR character_not_in_repertoire OR untranslatable_character THEN
    -- An unreadable snapshot cannot supply public metadata.
    RETURN;
END $$;

-- Older Content instances can still publish while the new version rolls out.
CREATE FUNCTION content_fill_publication_metadata() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF EXISTS (SELECT 1 FROM public.materials WHERE id = NEW.material_id AND kind = 'article') THEN
        SELECT fields.section, fields.reviewer_display_name INTO NEW.section, NEW.reviewer_display_name
        FROM public.content_snapshot_publication(NEW.snapshot, NEW.material_id, NEW.version, NEW.reviewer_id) AS fields;
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER content_older_publication_metadata
    BEFORE INSERT ON material_versions FOR EACH ROW
    WHEN (NEW.status = 'published' AND NEW.snapshot IS NOT NULL AND NEW.section IS NULL)
    EXECUTE FUNCTION content_fill_publication_metadata();

UPDATE material_versions AS v
SET (section, reviewer_display_name) = (
    SELECT fields.section, fields.reviewer_display_name
    FROM content_snapshot_publication(v.snapshot, v.material_id, v.version, v.reviewer_id) AS fields
)
FROM materials AS m
WHERE m.id = v.material_id AND m.current_version = v.version AND m.kind = 'article' AND m.deleted_at IS NULL
  AND v.status = 'published' AND v.published_at IS NOT NULL AND v.snapshot IS NOT NULL;

-- migrate:down
SET LOCAL search_path = public;

DROP TRIGGER content_older_publication_metadata ON material_versions;
DROP FUNCTION content_fill_publication_metadata();
DROP FUNCTION content_snapshot_publication(bytea, uuid, bigint, uuid);
DROP FUNCTION content_snapshot_field(bytea, integer, integer);
DROP FUNCTION content_snapshot_varint(bytea, integer);
ALTER TABLE material_versions DROP COLUMN section, DROP COLUMN reviewer_display_name;
