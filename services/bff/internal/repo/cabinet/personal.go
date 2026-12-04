package cabinet

import (
	"context"
	"encoding/json"
	"errors"
	"time"

	"github.com/jackc/pgx/v5"
	"portal/bff/internal/models"
)

// resumePersonalUpdate uses only the durable command/candidate. IAM's receipt
// makes a lost ack replay safe after logout, expiry or a cabinet commit failure.
// The old snapshot remains visible and both old/new SNILS stay reserved until a
// terminal IAM decision and local outcome commit atomically.
func (o *Owner) resumePersonalUpdate(ctx context.Context, subject string) error {
	return pgx.BeginFunc(ctx, o.DB, func(tx pgx.Tx) error {
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", subject); err != nil {
			return err
		}
		var command, candidate []byte
		if err := tx.QueryRow(ctx, "SELECT command,snapshot FROM cabinet_personal_updates WHERE subject=$1", subject).Scan(&command, &candidate); err != nil {
			if errors.Is(err, pgx.ErrNoRows) {
				return nil
			}
			return err
		}
		var m Command
		if err := json.Unmarshal(command, &m); err != nil {
			return err
		}
		var input models.PersonalInformationInput
		if err := json.Unmarshal(m.Body, &input); err != nil {
			return err
		}
		if m.Subject != subject || m.Action != "updatePersonalInformation" || input.Email == nil {
			return unavailable()
		}
		err := o.IAM.UpdateCabinetEmail(ctx, m.Subject, m.Session, m.ID, m.Operation, m.Issued, [32]byte(m.Fingerprint), *input.Email)
		var problem *models.Problem
		if err != nil && (!errors.As(err, &problem) || problem.Kind == models.Unavailable) {
			return err
		}
		op := models.Operation{ID: m.Operation, UpdatedAt: time.Now().UTC(), State: "succeeded", Resources: []models.Resource{}}
		if _, err := tx.Exec(ctx, "DELETE FROM cabinet_personal_updates WHERE subject=$1", subject); err != nil {
			return err
		}
		if problem != nil {
			op.State, op.Error = "rejected", problem
			// The old visible claim was never released, so refusal needs no
			// compensating write and can never conflict with a different patient.
			if _, err := tx.Exec(ctx, `DELETE FROM cabinet_snils_claims WHERE subject=$1
				AND snils IS DISTINCT FROM (SELECT snils FROM cabinet_records WHERE subject=$1)`, subject); err != nil {
				return err
			}
		} else if err := saveSnapshot(ctx, tx, subject, candidate); err != nil {
			// IAM may already have committed. Keep pending on every local error;
			// turning it into a business rejection would leave a partial update.
			return err
		}
		outcome, err := json.Marshal(op)
		if err != nil {
			return err
		}
		_, err = tx.Exec(ctx, "UPDATE cabinet_operations SET outcome=$3 WHERE subject=$1 AND intent=$2", subject, m.Key, outcome)
		return err
	})
}

// Recover pending decisions before polling new Kafka work. Closing the result
// set first also works with a one-connection pool.
func (o *Owner) recoverPending(ctx context.Context) error {
	rows, err := o.DB.Query(ctx, "SELECT subject::text FROM cabinet_personal_updates ORDER BY subject")
	if err != nil {
		return err
	}
	var subjects []string
	for rows.Next() {
		var subject string
		if err = rows.Scan(&subject); err != nil {
			rows.Close()
			return err
		}
		subjects = append(subjects, subject)
	}
	err = rows.Err()
	rows.Close()
	if err != nil {
		return err
	}
	for _, subject := range subjects {
		work, cancel := context.WithTimeout(ctx, 4*time.Second)
		err = o.resumePersonalUpdate(work, subject)
		cancel()
		if err != nil {
			return err
		}
	}
	return nil
}
