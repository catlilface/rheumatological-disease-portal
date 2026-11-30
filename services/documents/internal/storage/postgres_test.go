package storage

import (
	"context"
	"crypto/sha256"
	"database/sql"
	"os"
	"testing"
	"time"

	_ "github.com/jackc/pgx/v5/stdlib"
)

func TestPostgresLookup(t *testing.T) {
	dsn := os.Getenv("DOCUMENTS_TEST_DATABASE_URL")
	if dsn == "" {
		t.Skip("set DOCUMENTS_TEST_DATABASE_URL to a migrated, disposable Files database")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	db, err := sql.Open("pgx", dsn)
	if err != nil {
		t.Fatal("invalid test database configuration")
	}
	defer db.Close()
	var fileID, ownerID string
	err = db.QueryRowContext(ctx, `
		INSERT INTO public.stored_files (object_key, owner_id, report_id, source_result_id,
		    source_result_version, filename, media_type, size_bytes, sha256)
		VALUES ('test/' || uuidv7(), uuidv7(), uuidv7(), uuidv7(), 2, 'test.pdf',
		    'application/pdf', 3, sha256('PDF'))
		RETURNING id, owner_id`).Scan(&fileID, &ownerID)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() {
		cleanup, err := sql.Open("pgx", dsn)
		if err == nil {
			defer cleanup.Close()
			_, _ = cleanup.Exec("DELETE FROM public.stored_files WHERE id = $1", fileID)
		}
	})
	tokenHash := sha256.Sum256([]byte(fileID))
	if _, err := db.ExecContext(ctx, `
		INSERT INTO public.download_grants (file_id, subject_id, token_hash, expires_at)
		VALUES ($1, $2, $3, now() + interval '1 minute')`, fileID, ownerID, tokenHash[:]); err != nil {
		t.Fatal(err)
	}
	repo := Postgres{DB: db}
	document, grant, err := repo.Lookup(ctx, fileID, ownerID)
	if err != nil || document.OwnerID != ownerID || document.ResultVersion != 2 ||
		document.Size != 3 || document.SHA256 != sha256.Sum256([]byte("PDF")) || grant.Revoked || !grant.ExpiresAt.After(time.Now()) {
		t.Fatalf("database returned unexpected document or permission: %v", err)
	}
	if _, err := db.ExecContext(ctx, "UPDATE public.download_grants SET revoked_at = now() WHERE file_id = $1", fileID); err != nil {
		t.Fatal(err)
	}
	_, grant, err = repo.Lookup(ctx, fileID, ownerID)
	if err != nil || !grant.Revoked {
		t.Fatalf("revocation not visible: %v", err)
	}
}
