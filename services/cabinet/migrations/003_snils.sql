-- migrate:up
-- Optional integration identifier; derive it from the aggregate to avoid drift.
ALTER TABLE public.cabinet_records
    ADD COLUMN snils text GENERATED ALWAYS AS (NULLIF(snapshot->>'SNILS', '')) STORED,
    ADD CONSTRAINT cabinet_records_snils_format CHECK (
        snils IS NULL OR snils ~ '^[0-9]{3}-[0-9]{3}-[0-9]{3} [0-9]{2}$'
    ),
    ADD CONSTRAINT cabinet_records_snils_unique UNIQUE (snils);


-- Catch the expected uniqueness violation inside SQL, before PostgreSQL emits
-- an unhandled error DETAIL containing the integration identifier.
CREATE FUNCTION public.save_cabinet_snapshot(p_owner uuid, p_snapshot jsonb)
RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE violated text;
BEGIN
    INSERT INTO public.cabinet_records(subject,snapshot) VALUES(p_owner,p_snapshot)
        ON CONFLICT(subject) DO UPDATE SET snapshot=EXCLUDED.snapshot;
    RETURN true;
EXCEPTION WHEN unique_violation THEN
    GET STACKED DIAGNOSTICS violated = CONSTRAINT_NAME;
    IF violated <> 'cabinet_records_snils_unique' THEN RAISE; END IF;
    RETURN false;
END $$;

-- migrate:down
DROP FUNCTION public.save_cabinet_snapshot(uuid,jsonb);
ALTER TABLE public.cabinet_records DROP COLUMN snils;
