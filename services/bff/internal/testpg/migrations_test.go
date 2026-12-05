package testpg

import (
	"errors"
	"strings"
	"testing"
)

func TestApplyMigrationsStopsAtFirstFailure(t *testing.T) {
	failure := errors.New("SQL rejected")
	for _, tc := range []struct {
		owner     string
		messaging bool
		firstFile string
	}{
		{"bff", true, "001_messaging.sql"},
		{"cabinet", false, "002_cabinet.sql"},
	} {
		t.Run(tc.owner, func(t *testing.T) {
			calls := 0
			err := ApplyMigrations(tc.owner, tc.messaging, func(sql string) error {
				calls++
				if strings.TrimSpace(sql) == "" || strings.Contains(sql, "-- migrate:down") {
					t.Fatal("expected only forward migration SQL")
				}
				return failure
			})
			if calls != 1 || !errors.Is(err, failure) || !strings.Contains(err.Error(), tc.firstFile) {
				t.Fatalf("expected failure on %s, got %v after %d calls", tc.firstFile, err, calls)
			}
		})
	}
}
