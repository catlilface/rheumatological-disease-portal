-- migrate:up
CREATE TABLE public.cabinet_records (
    subject uuid PRIMARY KEY,
    snapshot jsonb NOT NULL
);
CREATE TABLE public.cabinet_operations (
    subject uuid NOT NULL,
    intent uuid NOT NULL,
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint) = 32),
    id uuid NOT NULL UNIQUE,
    outcome jsonb NOT NULL,
    PRIMARY KEY (subject, intent)
);
-- migrate:down
DROP TABLE public.cabinet_operations, public.cabinet_records;
