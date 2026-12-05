-- migrate:up
-- A subject can hold its visible SNILS and its pending replacement together.
-- One uniqueness domain covers both; an old value is released only at commit.
LOCK TABLE public.cabinet_records IN SHARE ROW EXCLUSIVE MODE;
CREATE TABLE public.cabinet_snils_claims (
    snils text PRIMARY KEY CHECK (snils ~ '^[0-9]{3}-[0-9]{3}-[0-9]{3} [0-9]{2}$'),
    subject uuid NOT NULL
);
CREATE INDEX cabinet_snils_claims_subject ON public.cabinet_snils_claims(subject);
INSERT INTO public.cabinet_snils_claims(snils,subject)
    SELECT snils,subject FROM public.cabinet_records WHERE snils IS NOT NULL;

CREATE TABLE public.cabinet_personal_updates (
    subject uuid PRIMARY KEY,
    intent uuid NOT NULL,
    command jsonb NOT NULL,
    snapshot jsonb NOT NULL,
    FOREIGN KEY(subject,intent) REFERENCES public.cabinet_operations(subject,intent)
);

CREATE FUNCTION public.reserve_cabinet_snils(p_owner uuid,p_snapshot jsonb)
RETURNS boolean LANGUAGE plpgsql AS $$
DECLARE wanted text := NULLIF(p_snapshot->>'SNILS','');
BEGIN
    IF wanted IS NULL THEN RETURN true; END IF;
    INSERT INTO public.cabinet_snils_claims(snils,subject) VALUES(wanted,p_owner)
        ON CONFLICT(snils) DO UPDATE SET subject=EXCLUDED.subject
        WHERE cabinet_snils_claims.subject=EXCLUDED.subject;
    RETURN FOUND;
END $$;

-- Ordinary/legacy writers must respect pending reservations too. Raising the
-- existing safe constraint name lets save_cabinet_snapshot return a refusal
-- without logging a uniqueness DETAIL containing the integration identifier.
CREATE FUNCTION public.guard_cabinet_snapshot() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE owner_id uuid;
BEGIN
    owner_id := CASE WHEN TG_OP='DELETE' THEN OLD.subject ELSE NEW.subject END;
    IF EXISTS(SELECT FROM public.cabinet_personal_updates WHERE subject=owner_id) THEN
        RAISE EXCEPTION 'Cabinet update pending' USING ERRCODE='40001';
    END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF;
    IF NOT public.reserve_cabinet_snils(NEW.subject,NEW.snapshot) THEN
        RAISE EXCEPTION 'SNILS already claimed' USING ERRCODE='23505',CONSTRAINT='cabinet_records_snils_unique';
    END IF;
    RETURN NEW;
END $$;
CREATE TRIGGER cabinet_snapshot_claim_guard BEFORE INSERT OR UPDATE OR DELETE
    ON public.cabinet_records FOR EACH ROW EXECUTE FUNCTION public.guard_cabinet_snapshot();

CREATE FUNCTION public.release_cabinet_snils() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP='DELETE' THEN
        DELETE FROM public.cabinet_snils_claims WHERE subject=OLD.subject;
    ELSE
        DELETE FROM public.cabinet_snils_claims
            WHERE subject=NEW.subject AND snils IS DISTINCT FROM NEW.snils;
    END IF;
    RETURN NULL;
END $$;
CREATE TRIGGER cabinet_snapshot_claim_release AFTER INSERT OR UPDATE OR DELETE
    ON public.cabinet_records FOR EACH ROW EXECUTE FUNCTION public.release_cabinet_snils();

-- migrate:down
DROP TRIGGER cabinet_snapshot_claim_release ON public.cabinet_records;
DROP TRIGGER cabinet_snapshot_claim_guard ON public.cabinet_records;
DROP FUNCTION public.release_cabinet_snils();
DROP FUNCTION public.guard_cabinet_snapshot();
DROP FUNCTION public.reserve_cabinet_snils(uuid,jsonb);
DROP TABLE public.cabinet_personal_updates, public.cabinet_snils_claims;
