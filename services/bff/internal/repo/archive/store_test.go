package archive

import (
	"os"
	"sync/atomic"
	"testing"

	"github.com/google/uuid"
	"portal/bff/internal/models"
	"portal/bff/internal/testpg"
)

func TestMain(m *testing.M) { os.Exit(testpg.Main(m.Run)) }
func uid() string           { return uuid.Must(uuid.NewV7()).String() }
func open(t *testing.T) *Store {
	t.Helper()
	s, err := Open(testpg.DSN(t))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { s.Close() })
	return s
}
func TestOperationWriteFailureRollsBackCabinetAndIntent(t *testing.T) {
	s := open(t)
	actor, key := uid(), uid()
	_, err := s.RunCabinet(actor, key, [32]byte{}, func(c *models.Cabinet) (models.Operation, error) {
		// The invalid operation ID fails after the cabinet update, inside the same transaction.
		return models.Operation{State: "succeeded"}, c.SetReminders(models.ReminderSettings{Timezone: "Europe/Moscow"})
	})
	if err == nil {
		t.Fatal("operation write should fail")
	}
	if used, err := s.HasCabinetIntent(actor, key); err != nil || used {
		t.Fatal("partial receipt", err)
	}
	if c, err := s.Cabinet(actor); err != nil || c.Reminders().Timezone != "UTC" {
		t.Fatal("partial cabinet update", err)
	}
}
func TestPatientHistoryAndCabinetSurviveRestart(t *testing.T) {
	alice, bob, resultID := uid(), uid(), uid()
	s := open(t)
	if _, err := s.RunCabinet(alice, uid(), [32]byte{}, func(c *models.Cabinet) (models.Operation, error) {
		return models.Operation{ID: uid(), State: "succeeded"}, c.SetReminders(models.ReminderSettings{Timezone: "Europe/Moscow"})
	}); err != nil {
		t.Fatal(err)
	}
	for _, version := range []int{1, 2} {
		if err := s.SaveResult(alice, models.Result{ResultRef: models.ResultRef{ID: resultID, Version: version}}); err != nil {
			t.Fatal(err)
		}
	}
	if err := s.Close(); err != nil {
		t.Fatal(err)
	}
	s = open(t)
	if c, err := s.Cabinet(alice); err != nil || c.Reminders().Timezone != "Europe/Moscow" {
		t.Fatal("lost cabinet", err)
	}
	for _, who := range []string{alice, bob} {
		p, err := s.History(who, models.Window{Limit: 1})
		if err != nil {
			t.Fatal(err)
		}
		if who == bob {
			if p.Total != 0 {
				t.Fatal("history leak")
			}
			if _, err := s.Result(who, models.ResultRef{ID: resultID, Version: 1}); err == nil {
				t.Fatal("exact result leak")
			}
		} else if p.Total != 2 || len(p.Items) != 1 || p.Items[0].Version != 2 {
			t.Fatal("lost versions", p)
		}
	}
}
func TestConcurrentCabinetRetryAcrossConnections(t *testing.T) {
	a, b := open(t), open(t)
	actor, key := uid(), uid()
	var applied atomic.Int32
	ids := make(chan string, 2)
	for _, s := range []*Store{a, b} {
		go func() {
			op, err := s.RunCabinet(actor, key, [32]byte{}, func(*models.Cabinet) (models.Operation, error) {
				applied.Add(1)
				return models.Operation{ID: uid(), State: "succeeded"}, nil
			})
			if err != nil {
				t.Error(err)
			}
			ids <- op.ID
		}()
	}
	first, second := <-ids, <-ids
	if first == "" || first != second || applied.Load() != 1 {
		t.Fatalf("duplicate retry: %s %s (%d mutations)", first, second, applied.Load())
	}
}

func TestSNILSUniqueConflictIsDurableBusinessRefusal(t *testing.T) {
	s := open(t)
	snils := "22233344455"
	run := func(actor string) models.Operation {
		t.Helper()
		id, err := s.RunCabinet(actor, uid(), [32]byte{}, func(c *models.Cabinet) (models.Operation, error) {
			return models.Operation{ID: uid(), State: "succeeded", Resources: []models.Resource{}}, c.SetSNILS(models.SNILSInput{SNILS: &snils})
		})
		if err != nil {
			t.Fatal("duplicate must produce a recorded outcome", err)
		}
		op, err := s.CabinetOperation(actor, id.ID)
		if err != nil {
			t.Fatal(err)
		}
		return op
	}
	if op := run(uid()); op.State != "succeeded" {
		t.Fatal(op.State)
	}
	second := uid()
	op := run(second)
	if op.State != "rejected" || op.Error == nil || op.Error.Code != "SNILS_ALREADY_EXISTS" {
		t.Fatal("missing duplicate refusal")
	}
	c, err := s.Cabinet(second)
	if err != nil || c.Onboarding().SNILS != nil {
		t.Fatal("conflicting profile saved")
	}
}
