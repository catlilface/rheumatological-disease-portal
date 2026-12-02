-- migrate:up
ALTER TABLE public.material_versions ADD COLUMN public_snapshot_sha256 bytea
    GENERATED ALWAYS AS (CASE WHEN status = 'published' THEN sha256(snapshot) END) STORED;

-- migrate:down
ALTER TABLE public.material_versions DROP COLUMN public_snapshot_sha256;
