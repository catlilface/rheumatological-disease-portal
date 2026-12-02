package storage

import (
	"bytes"
	"context"
	"database/sql"
	"errors"
	"io"
	"strings"

	"github.com/jackc/pgx/v5/pgconn"

	"portal/documents/internal/documents"
)

type Postgres struct{ DB *sql.DB }

// Inline report objects never fall back to an external object on a database miss.
type Objects struct {
	Postgres
	Legacy documents.Objects
}

func (p Objects) Open(ctx context.Context, key string) (io.ReadCloser, error) {
	if !strings.HasPrefix(key, "report/") {
		return p.Legacy.Open(ctx, key)
	}
	var data []byte
	err := p.DB.QueryRowContext(ctx, "SELECT pdf FROM public.report_exports WHERE file_id=$1", strings.TrimPrefix(key, "report/")).Scan(&data)
	if err != nil {
		return nil, documents.ErrUnavailable
	}
	return io.NopCloser(bytes.NewReader(data)), nil
}

func (p Postgres) Lookup(ctx context.Context, id, subject string) (documents.Document, documents.Grant, error) {
	var doc documents.Document
	var grant documents.Grant
	var expiry sql.NullTime
	var revoked sql.NullBool
	var digest []byte
	err := p.DB.QueryRowContext(ctx, `
		SELECT f.id::text, f.owner_id::text, f.object_key, f.report_id::text,
		       coalesce(f.source_result_id::text,''), coalesce(f.source_result_version,0), f.filename,
		       f.media_type, f.size_bytes, f.created_at, f.sha256, g.expires_at, g.revoked, f.doctor
		FROM public.stored_files f
		LEFT JOIN LATERAL (
			SELECT expires_at, revoked_at IS NOT NULL AS revoked
			FROM public.download_grants
			WHERE file_id = f.id AND subject_id = $2::uuid AND issued_at <= now()
			ORDER BY issued_at DESC, id DESC LIMIT 1
		) g ON true
		WHERE f.id = $1::uuid`, id, subject).Scan(
		&doc.ID, &doc.OwnerID, &doc.ObjectKey, &doc.ReportID, &doc.ResultID,
		&doc.ResultVersion, &doc.Filename, &doc.MediaType, &doc.Size, &doc.CreatedAt, &digest, &expiry, &revoked, &doc.Doctor,
	)
	var postgresError *pgconn.PgError
	if errors.Is(err, sql.ErrNoRows) || errors.As(err, &postgresError) && postgresError.Code == "22P02" {
		return doc, grant, documents.ErrDenied
	}
	if err != nil {
		return doc, grant, err
	}
	if len(digest) != len(doc.SHA256) {
		return doc, grant, documents.ErrChecksum
	}
	copy(doc.SHA256[:], digest)
	if expiry.Valid {
		grant.ExpiresAt = expiry.Time.UTC()
	}
	grant.Revoked = revoked.Bool
	return doc, grant, nil
}
