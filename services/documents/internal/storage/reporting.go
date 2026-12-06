package storage

import (
	"context"
	"crypto/ed25519"
	"crypto/sha256"
	"database/sql"
	"errors"
	"log"
	"time"

	"portal/documents/internal/documents"
	wire "portal/reportwire"
	"portal/reportwire/pdf"
)

// Reporting has only mis_reporting credentials. Both the immutable input and
// the durable handoff are authenticated ciphertext, with separate key scopes.
type Reporting struct {
	DB            *sql.DB
	Input, Output wire.Key
	Signer        ed25519.PrivateKey
	Authority     ReportAuthority
	Filer         Seaweed
	Publish       func(context.Context, string, []byte) error
}

func (w Reporting) Apply(ctx context.Context, id string, packet []byte) error {
	c, e := w.Input.Open(id, packet)
	if e != nil || !validID(id) || !validID(c.Operation) || !validID(c.Subject) || !validID(c.Session) || !validID(c.Report) {
		return nil
	}
	c.Size, c.Digest, c.ObjectKey, c.Failure = 0, nil, "", ""
	if c.Action != wire.Create {
		if (c.Action != wire.Issue && c.Action != wire.Revoke) || !validID(c.Share) || !c.Doctor {
			return nil
		}
		c.Lines = nil
		c.Spec = nil
		data, e := w.Output.SealArtifact(c, w.Signer)
		if e != nil {
			return e
		}
		return w.Publish(ctx, id, data)
	}
	if len(c.Lines) == 0 || len(c.Spec) == 0 || (!c.Doctor || c.Result != "") && (!validID(c.Result) || c.Version == 0) {
		return nil
	}
	tx, e := w.DB.BeginTx(ctx, nil)
	if e != nil {
		return e
	}
	defer tx.Rollback()
	_, e = tx.ExecContext(ctx, `INSERT INTO report_jobs(id,operation_id,owner_id,command_id) VALUES($1,$2,$3,$4) ON CONFLICT DO NOTHING`, c.Report, c.Operation, c.Subject, id)
	if e != nil {
		return e
	}
	_, e = tx.ExecContext(ctx, `INSERT INTO report_snapshots(job_id,result_id,result_version,template_version,locale,key_id,encrypted_inputs) SELECT id,NULLIF($2,'')::uuid,NULLIF($3,0),'pdf-v1','ru','snapshot-v1',$4 FROM report_jobs WHERE id=$1 AND operation_id=$5 AND owner_id=$6 ON CONFLICT DO NOTHING`, c.Report, c.Result, int64(c.Version), packet, c.Operation, c.Subject)
	if e != nil {
		return e
	}
	return tx.Commit()
}

// Claim durably before I/O. A crashed worker's claim expires; backoff is capped
// and applies per job so an unavailable object never blocks unrelated commands.
func (w Reporting) Run(ctx context.Context) {
	for ctx.Err() == nil {
		call, cancel := context.WithTimeout(ctx, 6*time.Second)
		var report, id string
		e := w.DB.QueryRowContext(call, `UPDATE report_jobs SET attempts=least(attempts+1,60), retry_at=now()+make_interval(secs=>least(60,8+attempts*2)) WHERE id=(SELECT id FROM report_jobs WHERE command_id IS NOT NULL AND delivered_at IS NULL AND retry_at<=now() ORDER BY retry_at,id LIMIT 1 FOR UPDATE SKIP LOCKED) RETURNING id,command_id`).Scan(&report, &id)
		if e == nil {
			e = w.deliver(call, report, id)
		}
		cancel()
		if e == nil {
			continue
		}
		if !errors.Is(e, sql.ErrNoRows) && ctx.Err() == nil {
			log.Print("report job deferred; retry scheduled")
		}
		select {
		case <-ctx.Done():
			return
		case <-time.After(200 * time.Millisecond):
		}
	}
}
func (w Reporting) deliver(ctx context.Context, report, id string) error {
	tx, e := w.DB.BeginTx(ctx, nil)
	if e != nil {
		return e
	}
	defer tx.Rollback()
	var handoff, original []byte
	e = tx.QueryRowContext(ctx, `SELECT j.handoff,s.encrypted_inputs FROM report_jobs j JOIN report_snapshots s ON s.job_id=j.id WHERE j.id=$1 AND j.delivered_at IS NULL FOR UPDATE OF j`, report).Scan(&handoff, &original)
	if e != nil {
		return e
	}
	if handoff == nil {
		c, e := w.Input.Open(id, original)
		if e != nil || c.Report != report {
			return errors.New("invalid durable snapshot")
		}
		c.Size, c.Digest, c.ObjectKey, c.Failure = 0, nil, "", ""
		lease, _, e := w.Authority.ReportCommand(ctx, c)
		if errors.Is(e, documents.ErrDenied) {
			c.Failure = "ACCESS_DENIED"
		} else if e != nil {
			return e
		} else {
			data, e := pdf.Render(c.Lines)
			if e != nil || len(data) == 0 || len(data) > wire.MaxPDF {
				c.Failure = "REPORT_TOO_LARGE"
			} else {
				if !time.Now().Before(lease) {
					return documents.ErrUnavailable
				}
				c.ObjectKey = "report/" + c.Report
				writeCtx, cancel := context.WithDeadline(ctx, lease)
				defer cancel()
				if e = w.Filer.PutReport(writeCtx, c.Report, data); e != nil {
					return e
				}
				digest := sha256.Sum256(data)
				c.Size, c.Digest = len(data), digest[:]
			}
		}
		c.Lines = nil
		handoff, e = w.Output.SealArtifact(c, w.Signer)
		if e != nil {
			return e
		}
		_, e = tx.ExecContext(ctx, `UPDATE report_jobs SET handoff=$2,status=CASE WHEN $3 THEN 'ready' ELSE 'failed' END,file_id=CASE WHEN $3 THEN id END WHERE id=$1`, c.Report, handoff, c.Failure == "")
		if e != nil {
			return e
		}
	}
	if e = tx.Commit(); e != nil {
		return e
	}
	if e = w.Publish(ctx, id, handoff); e != nil {
		return e
	}
	_, e = w.DB.ExecContext(ctx, `UPDATE report_jobs SET delivered_at=now() WHERE id=$1 AND delivered_at IS NULL`, report)
	return e
}
