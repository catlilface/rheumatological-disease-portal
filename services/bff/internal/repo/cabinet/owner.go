package cabinet

import (
	"bytes"
	"context"
	"crypto/cipher"
	"encoding/json"
	"errors"
	"log"
	"time"

	"github.com/google/uuid"
	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/twmb/franz-go/pkg/kgo"

	pb "portal/bff/internal/gen/cabinetv1"
	"portal/bff/internal/models"
	"portal/bff/internal/repo/iam"
)

type Owner struct {
	pb.UnimplementedCabinetQueriesServer
	DB  *pgxpool.Pool
	IAM *iam.Client
}

func decode[T any](body []byte, apply func(T) ([]models.Resource, error)) ([]models.Resource, error) {
	var x T
	if err := json.Unmarshal(body, &x); err != nil {
		return nil, models.Fail(models.Invalid, "VALIDATION_ERROR")
	}
	return apply(x)
}
func apply(c *models.Cabinet, m Command, now time.Time) ([]models.Resource, error) {
	switch m.Action {
	case "updateSnils":
		return decode(m.Body, func(x models.SNILSInput) ([]models.Resource, error) { return nil, c.SetSNILS(x) })
	case "finishOnboarding":
		return decode(m.Body, func(x models.OnboardingInput) ([]models.Resource, error) { return c.Finish(x, now, uid) })
	case "updateReminderSettings":
		return decode(m.Body, func(x models.ReminderSettings) ([]models.Resource, error) { return nil, c.SetRemindersAt(x, now) })
	case "addMedication", "updateMedication":
		return decode(m.Body, func(x models.Regimen) ([]models.Resource, error) { return c.SaveMedication(m.Target, x, now, uid) })
	case "stopMedication":
		return nil, c.StopMedication(m.Target, now)
	case "markIntake":
		return decode(m.Body, func(x models.Intake) ([]models.Resource, error) { return c.Mark(m.Target, x, now) })
	case "readNotification":
		return c.ReadAt(m.Target, now)
	case "createDiaryEntry", "replaceDiaryEntry":
		return decode(m.Body, func(x models.DiaryData) ([]models.Resource, error) { return c.SaveEntry(m.Target, x, uid) })
	case "deleteDiaryEntry":
		return nil, c.DeleteEntry(m.Target)
	}
	return nil, models.Fail(models.Invalid, "UNKNOWN_COMMAND")
}

// Invalid/unsigned records are inert. Never reserve a key or call IAM for them.
func unpack(a cipher.AEAD, r *kgo.Record) (m Command, ok bool) {
	if r.Topic != Topic || len(r.Value) < a.Overhead() || len(r.Key) != 32 {
		return
	}
	raw, e := a.Open(nil, nil, r.Value, aad(r))
	if e != nil || json.Unmarshal(raw, &m) != nil || !bytes.Equal(r.Key, routing(m.Subject)) {
		return
	}
	for _, id := range []string{m.Subject, m.Session, m.ID, m.Operation} {
		u, e := uuid.Parse(id)
		if e != nil || u.Version() != 7 {
			return
		}
	}
	_, e = uuid.Parse(m.Key)
	return m, e == nil && !m.Issued.IsZero()
}

type queryRow interface {
	QueryRow(context.Context, string, ...any) pgx.Row
}

func load(ctx context.Context, db queryRow, subject string) (*models.Cabinet, error) {
	var raw []byte
	c := models.NewCabinet()
	e := db.QueryRow(ctx, "SELECT snapshot FROM cabinet_records WHERE subject=$1", subject).Scan(&raw)
	if errors.Is(e, pgx.ErrNoRows) {
		return c, nil
	}
	if e == nil {
		e = json.Unmarshal(raw, c)
	}
	return c, e
}
func (o *Owner) execute(ctx context.Context, m Command) error {
	return pgx.BeginFunc(ctx, o.DB, func(tx pgx.Tx) error {
		// A transaction lock also serializes the first command for an empty cabinet.
		if _, err := tx.Exec(ctx, "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", m.Subject); err != nil {
			return err
		}
		var exists bool
		if err := tx.QueryRow(ctx, "SELECT EXISTS(SELECT FROM cabinet_operations WHERE subject=$1 AND intent=$2)", m.Subject, m.Key).Scan(&exists); err != nil || exists {
			return err
		}
		allowed, until, e := o.IAM.CheckCabinetCommand(ctx, m.Subject, m.Session, m.Action, m.ID, m.Operation, m.Issued)
		if e != nil {
			return e
		}
		now := time.Now().UTC()
		op := models.Operation{ID: m.Operation, UpdatedAt: now, State: "rejected", Resources: []models.Resource{}, Error: models.Fail(models.Forbidden, "ACCESS_DENIED")}
		if allowed {
			c, e := load(ctx, tx, m.Subject)
			if e != nil {
				return e
			}
			refs, e := apply(c, m, now)
			if e != nil {
				if !errors.As(e, &op.Error) {
					return e
				}
			} else {
				op.State = "succeeded"
				op.Error = nil
				if refs != nil {
					op.Resources = refs
				}
				raw, e := json.Marshal(c)
				if e != nil {
					return e
				}
				if e = saveSnapshot(ctx, tx, m.Subject, raw); e != nil {
					var problem *models.Problem
					if !errors.As(e, &problem) {
						return e
					}
					op.State, op.Error, op.Resources = "rejected", problem, []models.Resource{}
				}
			}
		}
		out, e := json.Marshal(op)
		if e != nil {
			return e
		}
		_, e = tx.Exec(ctx, "INSERT INTO cabinet_operations(subject,intent,fingerprint,id,outcome) VALUES($1,$2,$3,$4,$5)", m.Subject, m.Key, m.Fingerprint[:], op.ID, out)
		if e == nil && allowed && !time.Now().Before(until) {
			return unavailable()
		}
		return e
	})
}
func (o *Owner) Consume(ctx context.Context, k *kgo.Client, a cipher.AEAD) error {
	for ctx.Err() == nil {
		fetch := k.PollRecords(ctx, 1)
		if ctx.Err() != nil {
			break
		}
		for _, failure := range fetch.Errors() {
			// franz-go rejoins after a lost group session. Replacing the client
			// here leaves Kafka waiting for the old member's session to expire.
			var session *kgo.ErrGroupSession
			if !errors.As(failure.Err, &session) {
				return failure.Err
			}
			log.Print("cabinet consumer lost Kafka group session; rejoining")
		}
		for _, r := range fetch.Records() {
			if m, ok := unpack(a, r); ok {
				work, cancel := context.WithTimeout(ctx, 4*time.Second)
				e := o.execute(work, m)
				cancel()
				if e != nil {
					return e
				}
			}
			if e := k.CommitRecords(ctx, r); e != nil {
				return e
			}
		}
	}
	return ctx.Err()
}
