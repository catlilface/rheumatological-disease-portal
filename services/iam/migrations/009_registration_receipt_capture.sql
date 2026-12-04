-- migrate:up
SET LOCAL search_path = public;
-- Serialize the catch-up and trigger installation with legacy session writers.
LOCK TABLE public.auth_sessions IN SHARE ROW EXCLUSIVE MODE;

CREATE FUNCTION public.capture_registration_receipt() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO public.registration_receipts(session_id,email_hmac,password_hash)
        SELECT s.id,p.email_hmac,p.password_hash FROM public.auth_sessions s
        JOIN public.principals p ON p.id=s.principal_id
        WHERE s.id=NEW.id AND s.registration_request_id IS NOT NULL
        ON CONFLICT(session_id) DO NOTHING;
    RETURN NULL;
END $$;

-- Deferral lets the 008 application insert its own receipt first. The pre-008
-- application has no such INSERT, so the trigger supplies it at commit instead.
CREATE CONSTRAINT TRIGGER registration_receipt_capture
    AFTER INSERT OR UPDATE OF registration_request_id ON public.auth_sessions
    DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW WHEN (NEW.registration_request_id IS NOT NULL)
    EXECUTE FUNCTION public.capture_registration_receipt();

-- Fill any registrations accepted by old instances after migration 008's scan.
-- Existing immutable proofs must never be replaced with current credentials.
INSERT INTO public.registration_receipts(session_id,email_hmac,password_hash)
    SELECT s.id,p.email_hmac,p.password_hash FROM public.auth_sessions s
    JOIN public.principals p ON p.id=s.principal_id
    WHERE s.registration_request_id IS NOT NULL
    ON CONFLICT(session_id) DO NOTHING;

-- migrate:down
SET LOCAL search_path = public;
DROP TRIGGER registration_receipt_capture ON public.auth_sessions;
DROP FUNCTION public.capture_registration_receipt();
