DO $$ DECLARE material uuid; BEGIN
    INSERT INTO materials(kind,slug,editorial_code) VALUES ('doctor_route','fixture','FIXTURE') RETURNING id INTO material;
    -- Empty Protobuf bytes are sufficient for this schema-only fixture; the
    -- service tests persist and validate complete typed revision snapshots.
    INSERT INTO material_versions(material_id,version,title,summary,body_markdown,author_id,
                                  reviewer_id,reviewed_at,status,slug,snapshot,published_at)
      SELECT material,n,'t','s','b',uuidv7(),uuidv7(),now(),'published','fixture',''::bytea,now()
      FROM generate_series(1,2) AS n;
    UPDATE materials SET current_version=1 WHERE id=material;
    BEGIN
        UPDATE material_versions SET title='rewritten history' WHERE material_id=material;
        RAISE EXCEPTION 'mutable revision'; EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        UPDATE materials SET current_version=999 WHERE id=material;
        SET CONSTRAINTS material_current_revision IMMEDIATE;
        RAISE EXCEPTION 'missing current revision'; EXCEPTION WHEN foreign_key_violation THEN NULL;
    END;
    SET CONSTRAINTS material_current_revision DEFERRED;
    UPDATE materials SET current_version=2 WHERE id=material;
    IF (SELECT count(*) FROM materials m JOIN material_versions v
          ON v.material_id=m.id AND v.version=m.current_version WHERE m.id=material AND v.status='published') <> 1
    THEN RAISE EXCEPTION 'incorrect public pointer'; END IF;
END $$;
