package app

import (
	"bytes"
	"context"
	"crypto/sha256"
	"database/sql"
	"errors"
	"io"
	"net/http"
	"time"

	"portal/documents/cmd/config"
	"portal/documents/internal/storage"
	wire "portal/reportwire"
)

// Externalize is an offline, resumable upgrade, not a read-path fallback.
func Externalize(ctx context.Context, cfg config.Settings) error {
	db, e := sql.Open("pgx", cfg.Database)
	if e != nil {
		return e
	}
	defer db.Close()
	filer := storage.Seaweed{Base: cfg.Filer, HTTP: &http.Client{Timeout: 4 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}}
	for {
		done, e := externalizeOne(ctx, db, filer)
		if done || e != nil {
			return e
		}
	}
}
func externalizeOne(ctx context.Context, db *sql.DB, filer storage.Seaweed) (bool, error) {
	ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
	defer cancel()
	tx, e := db.BeginTx(ctx, nil)
	if e != nil {
		return false, e
	}
	defer tx.Rollback()
	var id, key string
	var data, digest []byte
	var size int
	e = tx.QueryRowContext(ctx, `SELECT file_id,object_key,pdf,sha256,size_bytes FROM report_exports JOIN stored_files ON id=file_id WHERE pdf IS NOT NULL ORDER BY file_id LIMIT 1 FOR UPDATE`).Scan(&id, &key, &data, &digest, &size)
	if errors.Is(e, sql.ErrNoRows) {
		return true, nil
	}
	if e != nil {
		return false, e
	}
	hash := sha256.Sum256(data)
	if key != "report/"+id || size != len(data) || !bytes.Equal(hash[:], digest) {
		return false, errors.New("preview metadata mismatch")
	}
	if e = filer.PutReport(ctx, id, data); e != nil {
		return false, e
	}
	body, e := filer.Open(ctx, key)
	if e != nil {
		return false, e
	}
	defer body.Close()
	got, e := io.ReadAll(io.LimitReader(body, wire.MaxPDF+1))
	if e != nil || !bytes.Equal(got, data) {
		return false, errors.New("preview object verification failed")
	}
	if _, e = tx.ExecContext(ctx, "UPDATE report_exports SET pdf=NULL WHERE file_id=$1", id); e != nil {
		return false, e
	}
	return false, tx.Commit()
}
