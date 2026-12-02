-- migrate:up
SET LOCAL search_path = public;
CREATE INDEX download_grants_lookup_idx
    ON download_grants (file_id, subject_id, issued_at DESC, id DESC);

-- migrate:down
SET LOCAL search_path = public;
DROP INDEX download_grants_lookup_idx;
