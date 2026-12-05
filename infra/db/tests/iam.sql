DO $$ DECLARE subject uuid; BEGIN
    INSERT INTO principals(kind) VALUES ('guest') RETURNING id INTO subject;
    INSERT INTO access_audit(subject_id,resource_type,resource_id,action,allowed,reason_code)
        VALUES (subject,'report',uuidv7(),'read',false,'denied');
    DELETE FROM principals WHERE id=subject;
    IF NOT EXISTS (SELECT FROM access_audit WHERE subject_id=subject AND NOT allowed) THEN RAISE EXCEPTION 'lost audit'; END IF;
    BEGIN
        INSERT INTO principals(id,kind) VALUES (gen_random_uuid(),'guest');
        RAISE EXCEPTION 'accepted UUIDv4'; EXCEPTION WHEN check_violation THEN NULL;
    END;
END $$;
DO $$ DECLARE subject uuid; request uuid := gen_random_uuid(); BEGIN
    INSERT INTO principals(kind) VALUES ('guest') RETURNING id INTO subject;
    INSERT INTO publication_restrictions VALUES (subject,'fixture',now());
    INSERT INTO publication_restriction_audit(actor_id,request_id,subject_id,active,reason,occurred_at,fingerprint,result)
        VALUES (uuidv7(),request,subject,true,'fixture',now(),''::bytea,''::bytea);
    DELETE FROM publication_restrictions WHERE subject_id=subject;
    DELETE FROM principals WHERE id=subject;
    IF NOT EXISTS (SELECT FROM publication_restriction_audit WHERE request_id=request) THEN RAISE EXCEPTION 'lost restriction audit'; END IF;
    BEGIN
        UPDATE publication_restriction_audit SET reason='rewritten' WHERE request_id=request;
        RAISE EXCEPTION 'mutable restriction audit'; EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        DELETE FROM publication_restriction_audit WHERE request_id=request;
        RAISE EXCEPTION 'deletable restriction audit'; EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
END $$;
