// Package archive stores BFF command receipts and patient snapshots in mis_bff.
package archive

import (
	"context"
	"database/sql"
	"encoding/json"
	"errors"
	"time"

	_ "github.com/jackc/pgx/v5/stdlib"
	"portal/bff/internal/models"
)

type Store struct{ *sql.DB }

func Open(dsn string) (*Store, error) {
	db, err := sql.Open("pgx", dsn)
	if err != nil {
		return nil, errors.New("invalid BFF database configuration")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 4*time.Second)
	defer cancel()
	if _, err = db.ExecContext(ctx, "SELECT 1 FROM content_command_intents LIMIT 0"); err != nil {
		db.Close()
		return nil, errors.New("BFF database unavailable or not migrated")
	}
	return &Store{db}, nil
}

// Serialize mutations even before the first row for this owner or intent exists.
func (s *Store) locked(key string, fn func(*sql.Tx) error) error {
	ctx, cancel := context.WithTimeout(context.Background(), 4*time.Second)
	defer cancel()
	tx, err := s.BeginTx(ctx, nil)
	if err != nil {
		return err
	}
	defer tx.Rollback()
	if _, err = tx.ExecContext(ctx, "SELECT pg_advisory_xact_lock(hashtextextended($1, 0))", key); err != nil {
		return err
	}
	if err = fn(tx); err != nil {
		return err
	}
	return tx.Commit()
}

type queryer interface{ QueryRow(string, ...any) *sql.Row }

func loadCabinet(q queryer, actor string) (*models.Cabinet, error) {
	c := models.NewCabinet()
	var raw []byte
	err := q.QueryRow("SELECT snapshot FROM patient_cabinets WHERE actor_id=$1", actor).Scan(&raw)
	if errors.Is(err, sql.ErrNoRows) {
		return c, nil
	}
	if err != nil {
		return nil, err
	}
	return c, json.Unmarshal(raw, c)
}
func (s *Store) Cabinet(actor string) (*models.Cabinet, error) { return loadCabinet(s, actor) }
func (s *Store) SaveResult(actor string, r models.Result) error {
	data, err := json.Marshal(r)
	if err != nil {
		return err
	}
	_, err = s.Exec("INSERT INTO patient_results(actor_id,result_id,revision,snapshot) VALUES($1,$2,$3,$4)", actor, r.ID, r.Version, data)
	return err
}
func (s *Store) Result(actor string, ref models.ResultRef) (models.Result, error) {
	var r models.Result
	var data []byte
	err := s.QueryRow("SELECT snapshot FROM patient_results WHERE actor_id=$1 AND result_id=$2 AND revision=$3", actor, ref.ID, ref.Version).Scan(&data)
	if errors.Is(err, sql.ErrNoRows) {
		return r, models.NotFound()
	}
	if err != nil {
		return r, err
	}
	err = json.Unmarshal(data, &r)
	return r, err
}
func (s *Store) History(actor string, w models.Window) (models.Page[models.Result], error) {
	p := models.Page[models.Result]{Limit: w.Limit, Offset: w.Offset, Items: []models.Result{}}
	var rows []byte
	err := s.QueryRow(`SELECT (SELECT count(*) FROM patient_results WHERE actor_id=$1), COALESCE(jsonb_agg(snapshot ORDER BY result_id DESC,revision DESC),'[]') FROM (SELECT result_id,revision,snapshot FROM patient_results WHERE actor_id=$1 ORDER BY result_id DESC,revision DESC LIMIT $2 OFFSET $3) page`, actor, w.Limit, w.Offset).Scan(&p.Total, &rows)
	if err == nil {
		err = json.Unmarshal(rows, &p.Items)
	}
	return p, err
}
