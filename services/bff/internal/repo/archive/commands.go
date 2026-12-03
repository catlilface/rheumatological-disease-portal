package archive

import (
	"bytes"
	"database/sql"
	"encoding/json"
	"errors"

	"portal/bff/internal/models"
	"portal/bff/pkg/idempotency"
)

// Snapshot, receipt and operation commit or roll back together. Rejected commands
// retain an outcome without persisting partial mutations to the cabinet.
func (s *Store) RunCabinet(actor, key string, fp idempotency.Fingerprint, execute func(*models.Cabinet) (models.Operation, error)) (models.OperationKey, error) {
	id := models.OperationKey{Actor: actor, Owner: "cabinet"}
	err := s.locked("cabinet:"+actor, func(tx *sql.Tx) error {
		var old []byte
		err := tx.QueryRow("SELECT fingerprint,operation_id FROM cabinet_operations WHERE actor_id=$1 AND request_key=$2", actor, key).Scan(&old, &id.ID)
		if err == nil {
			if !bytes.Equal(old, fp[:]) {
				return models.Fail(models.Conflict, "IDEMPOTENCY_KEY_REUSED")
			}
			return nil
		}
		if !errors.Is(err, sql.ErrNoRows) {
			return err
		}
		c, err := loadCabinet(tx, actor)
		if err != nil {
			return err
		}
		op, err := execute(c)
		if err != nil {
			return err
		}
		if op.State == "succeeded" {
			snapshot, err := json.Marshal(c)
			if err != nil {
				return err
			}
			var saved bool
			if err = tx.QueryRow("SELECT public.save_patient_cabinet_snapshot($1,$2)", actor, snapshot).Scan(&saved); err != nil {
				return err
			}
			if !saved {
				op.State, op.Error, op.Resources = "rejected", models.Fail(models.Conflict, "SNILS_ALREADY_EXISTS"), []models.Resource{}
			}

		}
		outcome, err := json.Marshal(op)
		if err != nil {
			return err
		}
		id.ID = op.ID
		_, err = tx.Exec("INSERT INTO cabinet_operations(actor_id,request_key,fingerprint,operation_id,outcome) VALUES($1,$2,$3,$4,$5)", actor, key, fp[:], op.ID, outcome)
		return err
	})
	if err != nil {
		return models.OperationKey{}, err
	}
	return id, nil
}
func (s *Store) HasCabinetIntent(actor, key string) (bool, error) {
	var used bool
	err := s.QueryRow("SELECT EXISTS(SELECT FROM cabinet_operations WHERE actor_id=$1 AND request_key=$2)", actor, key).Scan(&used)
	return used, err
}
func (s *Store) CabinetOperation(actor, id string) (models.Operation, error) {
	var op models.Operation
	var data []byte
	err := s.QueryRow("SELECT outcome FROM cabinet_operations WHERE actor_id=$1 AND operation_id=$2", actor, id).Scan(&data)
	if errors.Is(err, sql.ErrNoRows) {
		return op, models.NotFound()
	}
	if err == nil {
		err = json.Unmarshal(data, &op)
	}
	return op, err
}
