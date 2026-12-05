-- migrate:up
-- Keep the optional integration identifier unique in the legacy archive too.
ALTER TABLE public.patient_cabinets
    ADD COLUMN snils text GENERATED ALWAYS AS (NULLIF(snapshot->>'SNILS', '')) STORED,
    ADD CONSTRAINT patient_cabinets_snils_format CHECK (
        snils IS NULL OR snils ~ '^[0-9]{3}-[0-9]{3}-[0-9]{3} [0-9]{2}$'
    ),
    ADD CONSTRAINT patient_cabinets_snils_unique UNIQUE (snils);


-- Catch the expected uniqueness violation inside SQL, before PostgreSQL emits
-- an unhandled error DETAIL containing the integration identifier.
CREATE FUNCTION public.save_patient_cabinet_snapshot(p_owner uuid, p_snapshot jsonb)
RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE violated text;
BEGIN
    INSERT INTO public.patient_cabinets(actor_id,snapshot) VALUES(p_owner,p_snapshot)
        ON CONFLICT(actor_id) DO UPDATE SET snapshot=EXCLUDED.snapshot;
    RETURN true;
EXCEPTION WHEN unique_violation THEN
    GET STACKED DIAGNOSTICS violated = CONSTRAINT_NAME;
    IF violated <> 'patient_cabinets_snils_unique' THEN RAISE; END IF;
    RETURN false;
END $$;

-- migrate:down
DROP FUNCTION public.save_patient_cabinet_snapshot(uuid,jsonb);
ALTER TABLE public.patient_cabinets DROP COLUMN snils;
