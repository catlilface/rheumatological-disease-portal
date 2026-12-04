package cabinet

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"testing"
	"time"

	"github.com/jackc/pgx/v5/pgxpool"
	"portal/bff/internal/models"
	"portal/bff/internal/service"
)

// The external owner is represented at its commit/ack boundary; all cabinet
// staging, claim enforcement and recovery below use real PostgreSQL.
type personalIAM struct {
	allowed   bool
	result    error
	ackLost   bool
	committed bool
	receipt   string
}

func (a *personalIAM) CheckCabinetCommand(context.Context, string, string, string, string, string, time.Time) (bool, time.Time, error) {
	return a.allowed, time.Now().Add(time.Hour), nil
}
func (a *personalIAM) Session(context.Context, string) (*service.Login, error) {
	return nil, errors.New("unused read")
}
func (a *personalIAM) Check(context.Context, *service.Login, string, models.Resource, string) (time.Time, error) {
	return time.Time{}, errors.New("unused read")
}
func (a *personalIAM) UpdateCabinetEmail(_ context.Context, subject, session, command, operation string, issued time.Time, fp [32]byte, email string) error {
	identity := fmt.Sprint(subject, session, command, operation, issued.UTC().Format(time.RFC3339Nano), fp, email)
	if a.committed {
		if identity != a.receipt {
			return models.Fail(models.Conflict, "IDEMPOTENCY_KEY_REUSED")
		}
		return nil
	}
	if a.result != nil {
		return a.result
	}
	if !a.allowed {
		return models.Fail(models.Forbidden, "ACCESS_DENIED")
	}
	a.committed, a.receipt = true, identity
	if a.ackLost {
		a.ackLost = false
		return errors.New("simulated lost IAM acknowledgement")
	}
	return nil
}
func personalOwner(t *testing.T, auth *personalIAM) *Owner {
	t.Helper()
	db := snilsDatabase(t)
	cfg, err := pgxpool.ParseConfig(db.Config().ConnString())
	if err != nil {
		t.Fatal(err)
	}
	cfg.ConnConfig = db.Config().Copy()
	pool, err := pgxpool.NewWithConfig(context.Background(), cfg)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(pool.Close)
	return &Owner{DB: pool, IAM: auth}
}
func personalCommand(subject, body string) Command {
	return Command{Subject: subject, Session: uid(), Key: uid(), ID: uid(), Operation: uid(),
		Issued: time.Now().UTC(), Action: "updatePersonalInformation", Body: json.RawMessage(body)}
}
func personalSnapshot(t *testing.T, o *Owner, subject string) models.Onboarding {
	t.Helper()
	c, err := load(context.Background(), o.DB, subject)
	if err != nil {
		t.Fatal(err)
	}
	return c.Onboarding()
}
func claimAttempt(t *testing.T, o *Owner, value string, wantConflict bool) {
	t.Helper()
	tx, err := o.DB.Begin(context.Background())
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(context.Background())
	c := models.NewCabinet()
	if err = c.SetSNILS(models.SNILSInput{SNILS: &value}); err != nil {
		t.Fatal(err)
	}
	raw, _ := json.Marshal(c)
	err = saveSnapshot(context.Background(), tx, uid(), raw)
	var p *models.Problem
	if wantConflict && (!errors.As(err, &p) || p.Code != "SNILS_ALREADY_EXISTS") {
		t.Fatalf("reserved SNILS was not protected: %v", err)
	}
	if !wantConflict && err != nil {
		t.Fatal("released SNILS remained reserved", err)
	}
}
func operationState(t *testing.T, o *Owner, m Command) string {
	t.Helper()
	var state string
	if err := o.DB.QueryRow(context.Background(), "SELECT outcome->>'state' FROM cabinet_operations WHERE subject=$1 AND intent=$2", m.Subject, m.Key).Scan(&state); err != nil {
		t.Fatal(err)
	}
	return state
}
func seedPersonal(t *testing.T, o *Owner, subject string) {
	t.Helper()
	m := personalCommand(subject, `{"first_name":"Old","last_name":"Patient","snils":"00100200304"}`)
	if err := o.execute(context.Background(), m); err != nil {
		t.Fatal(err)
	}
	if state := operationState(t, o, m); state != "succeeded" {
		t.Fatal("personal fields update not applied", state)
	}
}
func TestPersonalUpdateRecoveryPreservesBothSNILSClaims(t *testing.T) {
	auth := &personalIAM{allowed: true, ackLost: true}
	o := personalOwner(t, auth)
	subject := uid()
	seedPersonal(t, o, subject)
	m := personalCommand(subject, `{"first_name":"New","last_name":"Surname","email":"new@example.test","snils":"11122233344"}`)
	if err := o.execute(context.Background(), m); err == nil {
		t.Fatal("lost IAM acknowledgement was treated as final")
	}
	if state := operationState(t, o, m); state != "pending" {
		t.Fatalf("uncertain update became %s", state)
	}
	before := personalSnapshot(t, o, subject)
	if before.FirstName != "Old" || before.LastName != "Patient" || *before.SNILS != "001-002-003 04" {
		t.Fatalf("pending candidate became visible: %+v", before)
	}
	claimAttempt(t, o, "00100200304", true)
	claimAttempt(t, o, "11122233344", true)
	// Startup recovery reuses IAM's durable receipt, even after logout. A later
	// command cannot erase or overtake the original pending candidate.
	auth.allowed = false
	restarted := &Owner{DB: o.DB, IAM: auth}
	if err := restarted.recoverPending(context.Background()); err != nil {
		t.Fatal(err)
	}
	after := personalSnapshot(t, o, subject)
	if after.FirstName != "New" || after.LastName != "Surname" || after.Email != "new@example.test" || *after.SNILS != "111-222-333 44" {
		t.Fatalf("recovery lost candidate fields: %+v", after)
	}
	if state := operationState(t, o, m); state != "succeeded" {
		t.Fatal("recovery did not finalize", state)
	}
	claimAttempt(t, o, "00100200304", false)
	claimAttempt(t, o, "11122233344", true)
	if err := restarted.execute(context.Background(), m); err != nil {
		t.Fatal("final replay needed fresh authorization", err)
	}
}
func TestPersonalEmailConflictKeepsVisibleSnapshotAndReleasesReplacement(t *testing.T) {
	auth := &personalIAM{allowed: true, result: models.Fail(models.Conflict, "EMAIL_ALREADY_EXISTS")}
	o := personalOwner(t, auth)
	subject := uid()
	seedPersonal(t, o, subject)
	m := personalCommand(subject, `{"first_name":"Uncommitted","email":"busy@example.test","snils":"11122233344"}`)
	if err := o.execute(context.Background(), m); err != nil {
		t.Fatal(err)
	}
	if state := operationState(t, o, m); state != "rejected" {
		t.Fatal("conflict not recorded", state)
	}
	current := personalSnapshot(t, o, subject)
	if current.FirstName != "Old" || current.Email != "" || *current.SNILS != "001-002-003 04" {
		t.Fatalf("email rejection changed profile: %+v", current)
	}
	claimAttempt(t, o, "00100200304", true)
	claimAttempt(t, o, "11122233344", false)
}
func TestPersonalIAMCommitSurvivesCabinetFinalizationRollback(t *testing.T) {
	auth := &personalIAM{allowed: true}
	o := personalOwner(t, auth)
	subject := uid()
	seedPersonal(t, o, subject)
	ctx := context.Background()
	_, err := o.DB.Exec(ctx, `ALTER TABLE cabinet_operations ADD CONSTRAINT test_commit_failure CHECK(outcome->>'state'<>'succeeded') NOT VALID`)
	if err != nil {
		t.Fatal(err)
	}
	m := personalCommand(subject, `{"email":"committed@example.test","snils":"11122233344"}`)
	if err = o.execute(ctx, m); err == nil {
		t.Fatal("forced local rollback did not fail")
	}
	if !auth.committed || operationState(t, o, m) != "pending" {
		t.Fatal("IAM commit or durable pending state lost")
	}
	claimAttempt(t, o, "00100200304", true)
	claimAttempt(t, o, "11122233344", true)
	if _, err = o.DB.Exec(ctx, "ALTER TABLE cabinet_operations DROP CONSTRAINT test_commit_failure"); err != nil {
		t.Fatal(err)
	}
	auth.allowed = false
	if err = o.execute(ctx, m); err != nil {
		t.Fatal("could not finish committed IAM receipt", err)
	}
	if got := personalSnapshot(t, o, subject).Email; got != "committed@example.test" {
		t.Fatal("cabinet failed to converge", got)
	}
}

func TestPersonalPendingDuplicateUsesOriginalEnvelopeAndCandidate(t *testing.T) {
	auth := &personalIAM{allowed: true, ackLost: true}
	o := personalOwner(t, auth)
	subject := uid()
	seedPersonal(t, o, subject)
	m := personalCommand(subject, `{"first_name":"Original","email":"original@example.test","snils":null}`)
	if err := o.execute(context.Background(), m); err == nil {
		t.Fatal("expected uncertain IAM ack")
	}
	duplicate := personalCommand(subject, `{"first_name":"Replacement"}`)
	duplicate.Key = m.Key // A retry can carry freshly allocated transport IDs.
	if err := o.execute(context.Background(), duplicate); err != nil {
		t.Fatal(err)
	}
	current := personalSnapshot(t, o, subject)
	if current.FirstName != "Original" || current.Email != "original@example.test" || current.SNILS != nil {
		t.Fatalf("duplicate replaced the durable envelope/candidate: %+v", current)
	}
	if operationState(t, o, m) != "succeeded" {
		t.Fatal("original operation not finalized")
	}
	claimAttempt(t, o, "00100200304", false)
}

func TestPersonalPendingUpdateFinishesBeforeLaterSubjectWrite(t *testing.T) {
	auth := &personalIAM{allowed: true, ackLost: true}
	o := personalOwner(t, auth)
	subject := uid()
	seedPersonal(t, o, subject)
	m := personalCommand(subject, `{"first_name":"First","last_name":"Committed","email":"ordered@example.test"}`)
	if err := o.execute(context.Background(), m); err == nil {
		t.Fatal("expected uncertain IAM ack")
	}
	later := personalCommand(subject, `{"first_name":"Later"}`)
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	if err := o.execute(ctx, later); err != nil {
		t.Fatal(err)
	}
	current := personalSnapshot(t, o, subject)
	if current.FirstName != "Later" || current.LastName != "Committed" || current.Email != "ordered@example.test" {
		t.Fatalf("later write overtook or lost pending candidate: %+v", current)
	}
	if operationState(t, o, m) != "succeeded" || operationState(t, o, later) != "succeeded" {
		t.Fatal("ordered outcomes not finalized")
	}
}

func TestPersonalPreparedUpdateRejectsRevokedSessionWithoutChangingSnapshot(t *testing.T) {
	auth := &personalIAM{allowed: true}
	o := personalOwner(t, auth)
	subject := uid()
	seedPersonal(t, o, subject)
	m := personalCommand(subject, `{"first_name":"Denied","email":"denied@example.test","snils":"11122233344"}`)
	staged, err := o.executeCommand(context.Background(), m)
	if err != nil || !staged {
		t.Fatal("could not prepare update", err)
	}
	auth.allowed = false // Revocation between the durable prepare and IAM commit.
	if err = o.recoverPending(context.Background()); err != nil {
		t.Fatal(err)
	}
	current := personalSnapshot(t, o, subject)
	if current.FirstName != "Old" || current.Email != "" || *current.SNILS != "001-002-003 04" {
		t.Fatalf("revoked update became visible: %+v", current)
	}
	if operationState(t, o, m) != "rejected" {
		t.Fatal("revoked operation not rejected")
	}
	claimAttempt(t, o, "00100200304", true)
	claimAttempt(t, o, "11122233344", false)
}

func TestPersonalSNILSConflictNeverChangesIAMEmail(t *testing.T) {
	auth := &personalIAM{allowed: true}
	o := personalOwner(t, auth)
	subject := uid()
	seedPersonal(t, o, subject)
	occupied := personalCommand(uid(), `{"snils":"11122233344"}`)
	if err := o.execute(context.Background(), occupied); err != nil {
		t.Fatal(err)
	}
	m := personalCommand(subject, `{"first_name":"Refused","email":"must-not-change@example.test","snils":"11122233344"}`)
	if err := o.execute(context.Background(), m); err != nil {
		t.Fatal(err)
	}
	if auth.committed || operationState(t, o, m) != "rejected" {
		t.Fatal("SNILS conflict reached the external email mutation")
	}
	current := personalSnapshot(t, o, subject)
	if current.FirstName != "Old" || current.Email != "" || *current.SNILS != "001-002-003 04" {
		t.Fatalf("SNILS conflict changed the profile: %+v", current)
	}
}
