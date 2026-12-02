INSERT INTO cabinet_records(subject, snapshot) VALUES (uuidv7(), '{"Name":"fixture"}');
DO $$ BEGIN
    BEGIN
        INSERT INTO cabinet_operations VALUES(uuidv7(),uuidv7(),decode('ff','hex'),uuidv7(),'{}');
        RAISE EXCEPTION 'Invalid fingerprint accepted';
    EXCEPTION WHEN check_violation THEN NULL;
    END;
END $$;
