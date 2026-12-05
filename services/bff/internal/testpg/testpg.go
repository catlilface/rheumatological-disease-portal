// Package testpg provides a migrated, disposable PostgreSQL for integration tests.
// A runner that already owns one can pass BFF_TEST_DSN instead.
package testpg

import (
	"context"
	"database/sql"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/google/uuid"
	_ "github.com/jackc/pgx/v5/stdlib"
)

var once sync.Once
var dsn, container string
var setupErr error

func Main(run func() int) int {
	code := run()
	if container != "" {
		if err := exec.Command("docker", "rm", "-f", container).Run(); err != nil {
			fmt.Fprintln(os.Stderr, "could not remove test PostgreSQL")
			return 1
		}
	}
	return code
}

func DSN(t testing.TB) string {
	t.Helper()
	if value := os.Getenv("BFF_TEST_DSN"); value != "" {
		return value
	}
	once.Do(func() { setupErr = start() })
	if setupErr != nil {
		t.Fatalf("start test PostgreSQL: %v", setupErr)
	}
	return dsn
}

func start() error {
	password := uuid.NewString()
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Minute)
	defer cancel()
	cmd := exec.CommandContext(ctx, "docker", "run", "--detach", "--rm", "--tmpfs", "/var/lib/postgresql", "-p", "127.0.0.1::5432", "-e", "POSTGRES_PASSWORD", "postgres:19.0-alpine3.24")
	cmd.Env = append(os.Environ(), "POSTGRES_PASSWORD="+password)
	cmd.Stderr = os.Stderr
	out, err := cmd.Output()
	if err != nil {
		return err
	}
	container = strings.TrimSpace(string(out))
	out, err = exec.CommandContext(ctx, "docker", "port", container, "5432/tcp").Output()
	if err != nil {
		return err
	}
	dsn = "postgres://postgres:" + password + "@" + strings.TrimSpace(string(out)) + "/postgres?sslmode=disable"
	db, err := sql.Open("pgx", dsn)
	if err != nil {
		return err
	}
	defer db.Close()
	for db.PingContext(ctx) != nil {
		select {
		case <-ctx.Done():
			return ctx.Err()
		case <-time.After(100 * time.Millisecond):
		}
	}
	_, here, _, _ := runtime.Caller(0)
	root := filepath.Join(filepath.Dir(here), "../../../..")
	files, err := filepath.Glob(filepath.Join(root, "services/bff/migrations/*.sql"))
	if err != nil {
		return err
	}
	for _, path := range append([]string{filepath.Join(root, "infra/db/common/001_messaging.sql")}, files...) {
		b, err := os.ReadFile(path)
		if err != nil {
			return err
		}
		up, _, _ := strings.Cut(string(b), "-- migrate:down")
		if _, err = db.ExecContext(ctx, up); err != nil {
			return fmt.Errorf("%s: %w", filepath.Base(path), err)
		}
	}
	return nil
}
