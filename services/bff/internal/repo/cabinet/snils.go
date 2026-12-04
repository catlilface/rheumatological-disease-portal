package cabinet

import (
	"context"
	"github.com/jackc/pgx/v5"
	"portal/bff/internal/models"
)

// The SQL function catches expected uniqueness failures before PostgreSQL can
// log their DETAIL. Its subtransaction leaves this outcome transaction usable.
func saveSnapshot(ctx context.Context, tx pgx.Tx, subject string, snapshot []byte) error {
	var saved bool
	if err := tx.QueryRow(ctx, "SELECT public.save_cabinet_snapshot($1,$2)", subject, snapshot).Scan(&saved); err != nil {
		return err
	}
	if !saved {
		return models.Fail(models.Conflict, "SNILS_ALREADY_EXISTS")
	}
	return nil
}
