package cabinet

import (
	"context"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"runtime"
	"strings"
	"testing"
	"time"

	"github.com/jackc/pgx/v5"
	"github.com/jackc/pgx/v5/pgconn"
	"portal/bff/internal/models"
	"portal/bff/internal/testpg"
)

func TestMain(m *testing.M) { os.Exit(testpg.Main(m.Run)) }
func snilsDatabase(t *testing.T) *pgx.Conn {
	t.Helper()
	ctx := context.Background()
	config, err := pgx.ParseConfig(testpg.DSN(t))
	if err != nil {
		t.Fatal(err)
	}
	admin, err := pgx.ConnectConfig(ctx, config)
	if err != nil {
		t.Fatal(err)
	}
	name := "cabinet_snils_" + strings.ReplaceAll(uid(), "-", "")
	if _, err = admin.Exec(ctx, "CREATE DATABASE "+name); err != nil {
		t.Fatal(err)
	}
	cfg := config.Copy()
	cfg.Database = name
	conn, err := pgx.ConnectConfig(ctx, cfg)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { conn.Close(ctx); admin.Exec(ctx, "DROP DATABASE "+name+" WITH (FORCE)"); admin.Close(ctx) })
	_, here, _, _ := runtime.Caller(0)
	migrations, _ := filepath.Glob(filepath.Join(filepath.Dir(here), "../../../../../services/cabinet/migrations/*.sql"))
	if len(migrations) == 0 {
		t.Fatal("cabinet migrations not found")
	}
	for _, path := range migrations {
		raw, err := os.ReadFile(path)
		if err != nil {
			t.Fatal(err)
		}
		up, _, _ := strings.Cut(string(raw), "-- migrate:down")
		if _, err = conn.Exec(ctx, up); err != nil {
			t.Fatal(err)
		}
	}
	return conn
}
func TestSNILSDatabaseUniqueConstraint(t *testing.T) {
	db := snilsDatabase(t)
	ctx := context.Background()
	insert := func(snils *string) error {
		c := models.NewCabinet()
		if err := c.SetSNILS(models.SNILSInput{SNILS: snils}); err != nil {
			return err
		}
		raw, _ := json.Marshal(c)
		_, err := db.Exec(ctx, "INSERT INTO cabinet_records(subject,snapshot) VALUES($1,$2)", uid(), raw)
		return err
	}
	if err := insert(nil); err != nil {
		t.Fatal(err)
	}
	if err := insert(nil); err != nil {
		t.Fatal("multiple optional values rejected", err)
	}
	value := "00100200304"
	if err := insert(&value); err != nil {
		t.Fatal(err)
	}
	value = "001-002-003 04"
	err := insert(&value)
	var pg *pgconn.PgError
	if !errors.As(err, &pg) || pg.Code != "23505" || pg.ConstraintName != "cabinet_records_snils_unique" {
		t.Fatalf("database did not enforce unique SNILS, code %T", err)
	}
}

func TestSNILSOwnerDispatch(t *testing.T) {
	c := models.NewCabinet()
	if _, err := apply(c, Command{Action: "updateSnils", Body: json.RawMessage(`{"snils":"00100200304"}`)}, time.Now()); err != nil {
		t.Fatal(err)
	}
	if c.Onboarding().SNILS == nil || *c.Onboarding().SNILS != "001-002-003 04" {
		t.Fatal("owner did not apply SNILS command")
	}
}

func TestSNILSConflictLeavesTransactionUsable(t *testing.T) {
	db := snilsDatabase(t)
	ctx := context.Background()
	first, second := uid(), uid()
	c := models.NewCabinet()
	snils := "00100200304"
	_ = c.SetSNILS(models.SNILSInput{SNILS: &snils})
	raw, _ := json.Marshal(c)
	tx, err := db.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	if err = saveSnapshot(ctx, tx, first, raw); err != nil {
		t.Fatal(err)
	}
	if err = tx.Commit(ctx); err != nil {
		t.Fatal(err)
	}
	tx, err = db.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx)
	err = saveSnapshot(ctx, tx, second, raw)
	var problem *models.Problem
	if !errors.As(err, &problem) || problem.Code != "SNILS_ALREADY_EXISTS" {
		t.Fatal("expected safe business refusal")
	}
	if _, err = tx.Exec(ctx, "INSERT INTO cabinet_operations(subject,intent,fingerprint,id,outcome) VALUES($1,$2,$3,$4,'{\"state\":\"rejected\"}')", second, uid(), make([]byte, 32), uid()); err != nil {
		t.Fatal("transaction left aborted", err)
	}
	if err = tx.Commit(ctx); err != nil {
		t.Fatal(err)
	}
	var count int
	if err = db.QueryRow(ctx, "SELECT count(*) FROM cabinet_records WHERE subject=$1", second).Scan(&count); err != nil || count != 0 {
		t.Fatal("conflicting snapshot persisted")
	}
}

func TestSNILSPendingReservationBlocksOrdinaryWriter(t *testing.T) {
	db := snilsDatabase(t)
	ctx := context.Background()
	// This fixture represents a durable reservation while the other owner is
	// being called. It must participate in the ordinary snapshot write path.
	_, err := db.Exec(ctx, `CREATE TABLE IF NOT EXISTS cabinet_snils_claims
		(snils text PRIMARY KEY, subject uuid NOT NULL)`)
	if err != nil {
		t.Fatal(err)
	}
	_, err = db.Exec(ctx, "INSERT INTO cabinet_snils_claims(snils,subject) VALUES('001-002-003 04',$1)", uid())
	if err != nil {
		t.Fatal(err)
	}
	c := models.NewCabinet()
	value := "00100200304"
	if err = c.SetSNILS(models.SNILSInput{SNILS: &value}); err != nil {
		t.Fatal(err)
	}
	raw, _ := json.Marshal(c)
	tx, err := db.Begin(ctx)
	if err != nil {
		t.Fatal(err)
	}
	defer tx.Rollback(ctx)
	err = saveSnapshot(ctx, tx, uid(), raw)
	var problem *models.Problem
	if !errors.As(err, &problem) || problem.Code != "SNILS_ALREADY_EXISTS" {
		t.Fatalf("ordinary writer acquired a pending patient's SNILS: %v", err)
	}
	if _, err = tx.Exec(ctx, "SELECT 1"); err != nil {
		t.Fatal("business conflict aborted transaction", err)
	}
}
