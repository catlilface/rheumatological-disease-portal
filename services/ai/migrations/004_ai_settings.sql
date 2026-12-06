-- migrate:up
SET LOCAL search_path = public;
CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public;
CREATE TABLE public.ai_settings (
    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
    enabled boolean NOT NULL DEFAULT false,
    hostname text NOT NULL DEFAULT '' CHECK (length(hostname) <= 2048),
    model text NOT NULL DEFAULT '' CHECK (length(model) <= 256),
    api_key bytea CHECK (octet_length(api_key) BETWEEN 1 AND 10000),
    timeout_seconds double precision NOT NULL DEFAULT 45 CHECK (timeout_seconds BETWEEN 0.1 AND 300),
    max_output_tokens integer NOT NULL DEFAULT 1024 CHECK (max_output_tokens BETWEEN 1 AND 8192),
    max_history_pairs integer NOT NULL DEFAULT 10 CHECK (max_history_pairs BETWEEN 1 AND 100),
    max_context_chars integer NOT NULL DEFAULT 24000 CHECK (max_context_chars BETWEEN 2048 AND 200000),
    CHECK (NOT enabled OR (hostname <> '' AND model <> '' AND api_key IS NOT NULL))
);
INSERT INTO public.ai_settings DEFAULT VALUES;
REVOKE INSERT, DELETE ON public.ai_settings FROM mis_ai_app;

-- migrate:down
SET LOCAL search_path = public;
DROP TABLE public.ai_settings;
