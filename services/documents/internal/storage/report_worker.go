package storage

import (
	"context"
	"crypto/ed25519"

	"database/sql"
	"errors"
	"github.com/google/uuid"
	"github.com/twmb/franz-go/pkg/kgo"
	"portal/documents/internal/documents"
	wire "portal/reportwire"
	"time"
)

type ReportAuthority interface {
	ReportCommand(context.Context, wire.Command) (time.Time, int64, error)
}
type Worker struct {
	Postgres
	Authority ReportAuthority
	Key       wire.Key
	Verifier  ed25519.PublicKey
}

func validID(s string) bool {
	v, e := uuid.Parse(s)
	return e == nil && v.Version() == 7 && v.String() == s
}
func (w Worker) Apply(ctx context.Context, key string, value []byte) error {
	c, e := w.Key.OpenArtifact(key, value, w.Verifier)
	if e != nil || !validID(c.ID) || !validID(c.Operation) || !validID(c.Subject) || !validID(c.Session) || !validID(c.Report) {
		return nil
	} // unauthenticated records have no trusted operation to reject
	switch c.Action {
	case wire.Create:
		if len(c.Lines) != 0 || (c.Failure != "" && c.Failure != "ACCESS_DENIED" && c.Failure != "REPORT_TOO_LARGE") || (c.Failure == "" && (c.ObjectKey != "report/"+c.Report || c.Size <= 0 || c.Size > wire.MaxPDF || len(c.Digest) != 32)) || (!c.Doctor || c.Result != "") && (!validID(c.Result) || c.Version == 0) {
			return nil
		}
	case wire.Issue, wire.Revoke:
		if !validID(c.Share) || !c.Doctor {
			return nil
		}
	default:
		return nil
	}
	tx, e := w.DB.BeginTx(ctx, nil)
	if e != nil {
		return e
	}
	defer tx.Rollback()
	if _, e = tx.ExecContext(ctx, "SELECT pg_advisory_xact_lock(hashtextextended($1,0))", c.Operation); e != nil {
		return e
	}
	var exists bool
	if e = tx.QueryRowContext(ctx, "SELECT EXISTS(SELECT FROM report_operations WHERE id=$1)", c.Operation).Scan(&exists); e != nil || exists {
		return e
	}
	lease, generation, e := w.Authority.ReportCommand(ctx, c)
	denied := errors.Is(e, documents.ErrDenied)
	if e != nil && !denied {
		return e
	}
	failureCode := "ACCESS_DENIED"
	if !denied && c.Failure != "" {
		denied = true
		failureCode = c.Failure
	}
	resource := c.Report
	if c.Action != wire.Create {
		resource = c.Share
	}
	if !denied {
		switch c.Action {
		case wire.Create:
			_, e = tx.ExecContext(ctx, `INSERT INTO stored_files(id,owner_id,report_id,object_key,source_result_id,source_result_version,filename,media_type,size_bytes,sha256,doctor,created_at) VALUES($1::uuid,$2,$1::uuid,$9,NULLIF($3,'')::uuid,NULLIF($4,0),'report.pdf','application/pdf',$5,$6,$7,$8)`, c.Report, c.Subject, c.Result, int64(c.Version), c.Size, c.Digest, c.Doctor, c.At, c.ObjectKey)
			if e == nil {
				_, e = tx.ExecContext(ctx, "INSERT INTO report_exports(file_id,specification) VALUES($1,$2)", c.Report, string(c.Spec))
			}
			if e == nil {
				_, e = tx.ExecContext(ctx, `INSERT INTO download_grants(file_id,subject_id,token_hash,expires_at) VALUES($1,$2,sha256(uuid_send(uuidv7())),now()+interval '30 days')`, c.Report, c.Subject)
			}
		case wire.Issue:
			if generation <= 0 {
				return documents.ErrUnavailable
			}
			var res sql.Result
			res, e = tx.ExecContext(ctx, `INSERT INTO report_doctor_shares(id,file_id,origin,issued_at,expires_at,consent_generation) SELECT $3,f.id,$4,statement_timestamp(),least(g.expires_at,statement_timestamp()+interval '24 hours'),$5 FROM stored_files f JOIN LATERAL(SELECT expires_at,revoked_at FROM download_grants WHERE file_id=f.id AND subject_id=f.owner_id AND issued_at<=now() ORDER BY issued_at DESC,id DESC LIMIT 1)g ON true WHERE f.id=$1 AND f.owner_id=$2 AND doctor AND g.revoked_at IS NULL AND g.expires_at>statement_timestamp()`, c.Report, c.Subject, c.Share, c.Origin, generation)
			if e == nil {
				n, _ := res.RowsAffected()
				denied = n != 1
				if denied {
					failureCode = "NOT_FOUND"
					var nonDoctor bool
					e = tx.QueryRowContext(ctx, "SELECT EXISTS(SELECT FROM stored_files WHERE id=$1 AND owner_id=$2 AND NOT doctor)", c.Report, c.Subject).Scan(&nonDoctor)
					if nonDoctor {
						failureCode = "DOCTOR_REPORT_REQUIRED"
					}
				}
			}
		case wire.Revoke:
			failureCode = "NOT_FOUND"
			var res sql.Result
			res, e = tx.ExecContext(ctx, `UPDATE report_doctor_shares s SET revoked_at=coalesce(revoked_at,statement_timestamp()) FROM stored_files f WHERE s.id=$3 AND s.file_id=f.id AND f.id=$1 AND f.owner_id=$2 AND f.doctor`, c.Report, c.Subject, c.Share)
			if e == nil {
				n, _ := res.RowsAffected()
				denied = n != 1
			}
		}
		if e != nil {
			return e
		}
	}
	if !denied {
		failureCode = ""
	}
	_, e = tx.ExecContext(ctx, `INSERT INTO report_operations(id,command_id,owner_id,doctor,action,resource_id,failure_code) VALUES($1,$2,$3,$4,$5,$6,NULLIF($7,''))`, c.Operation, c.ID, c.Subject, c.Doctor, c.Action, resource, failureCode)
	if e != nil {
		return e
	}
	if !denied && !time.Now().Before(lease) {
		return documents.ErrUnavailable
	}
	return tx.Commit()
}

// Acknowledge only after the service durably accepts the record. Keep a
// transiently failing record in hand; do not advance to the next partition offset.
func Consume(ctx context.Context, k *kgo.Client, apply func(context.Context, string, []byte) error) {
	for ctx.Err() == nil {
		fs := k.PollRecords(ctx, 1)
		records := fs.Records()
		if len(records) == 0 {
			select {
			case <-ctx.Done():
				return
			case <-time.After(100 * time.Millisecond):
			}
			continue
		}
		r := records[0]
		for ctx.Err() == nil {
			call, cancel := context.WithTimeout(ctx, 4*time.Second)
			e := apply(call, string(r.Key), r.Value)
			cancel()
			if e == nil && k.CommitRecords(ctx, r) == nil {
				break
			}
			select {
			case <-ctx.Done():
				return
			case <-time.After(time.Second):
			}
		}
	}
}
