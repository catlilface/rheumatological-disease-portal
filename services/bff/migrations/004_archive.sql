-- migrate:up
SET LOCAL search_path = public;
-- Transport state: a Kafka acknowledgement is not the Content operation outcome.
CREATE TABLE content_command_intents (
    actor_id uuid_v7 NOT NULL,
    request_key uuid NOT NULL,
    intent jsonb NOT NULL,
    PRIMARY KEY (actor_id, request_key)
);
CREATE TABLE patient_cabinets (
    actor_id uuid_v7 PRIMARY KEY,
    snapshot jsonb NOT NULL
);
CREATE TABLE cabinet_operations (
    actor_id uuid_v7 NOT NULL,
    request_key uuid NOT NULL,
    fingerprint bytea NOT NULL CHECK (octet_length(fingerprint)=32),
    operation_id uuid_v7 NOT NULL UNIQUE,
    outcome jsonb NOT NULL,
    PRIMARY KEY (actor_id, request_key)
);
CREATE TABLE patient_results (
    actor_id uuid_v7 NOT NULL,
    result_id uuid_v7 NOT NULL,
    revision integer NOT NULL CHECK (revision > 0),
    snapshot jsonb NOT NULL,
    PRIMARY KEY (actor_id, result_id, revision)
);

-- migrate:down
SET LOCAL search_path = public;
DROP TABLE patient_results, cabinet_operations, patient_cabinets, content_command_intents;
