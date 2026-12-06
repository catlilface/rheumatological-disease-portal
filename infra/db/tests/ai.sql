DO $$ DECLARE article uuid := uuidv7(); BEGIN
    IF NOT EXISTS (SELECT 1 FROM ai_settings WHERE singleton AND NOT enabled AND api_key IS NULL
        AND timeout_seconds=45 AND max_output_tokens=1024 AND max_history_pairs=10 AND max_context_chars=24000)
        THEN RAISE EXCEPTION 'missing safe AI defaults'; END IF;
    BEGIN
        DELETE FROM ai_settings;
        RAISE EXCEPTION 'removed singleton'; EXCEPTION WHEN insufficient_privilege THEN NULL;
    END;
    BEGIN
        UPDATE ai_settings SET enabled=true;
        RAISE EXCEPTION 'enabled incomplete provider'; EXCEPTION WHEN check_violation THEN NULL;
    END;
    INSERT INTO article_projection(article_id,version,published,snapshot) VALUES (article,1,true,'{}');
    UPDATE article_projection SET version=2, deleted=true, published=false, snapshot=NULL WHERE article_id=article;
    BEGIN
        UPDATE article_projection SET version=1, deleted=false, published=true, snapshot='{}' WHERE article_id=article;
        RAISE EXCEPTION 'resurrected stale article'; EXCEPTION WHEN check_violation THEN NULL;
    END;
END $$;
