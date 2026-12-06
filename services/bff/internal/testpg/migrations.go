package testpg

import (
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"strings"
)

// ApplyMigrations loads up SQL for a disposable owner database. Some fixtures
// exercise only owner tables and deliberately omit the messaging schema.
func ApplyMigrations(owner string, includeMessaging bool, exec func(string) error) error {
	_, here, _, _ := runtime.Caller(0)
	root := filepath.Join(filepath.Dir(here), "../../../..")
	files, err := filepath.Glob(filepath.Join(root, "services", owner, "migrations", "*.sql"))
	if err != nil {
		return err
	}
	if len(files) == 0 {
		return fmt.Errorf("no migrations found for %s", owner)
	}
	if includeMessaging {
		files = append([]string{filepath.Join(root, "infra/db/common/001_messaging.sql")}, files...)
	}
	for _, path := range files {
		b, err := os.ReadFile(path)
		if err != nil {
			return err
		}
		up, _, _ := strings.Cut(string(b), "-- migrate:down")
		if err := exec(up); err != nil {
			return fmt.Errorf("%s: %w", filepath.Base(path), err)
		}
	}
	return nil
}
