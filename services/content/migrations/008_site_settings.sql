-- migrate:up
SET LOCAL search_path = public;
CREATE TABLE site_setting_versions (
    id uuid_v7 PRIMARY KEY, field text NOT NULL, version bigint NOT NULL CHECK(version>0),
    value text NOT NULL, author uuid_v7 NOT NULL, published_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE(field,version)
);
REVOKE UPDATE, DELETE ON site_setting_versions FROM mis_content_app;
-- migrate:down
DROP TABLE site_setting_versions;
