package archive

import (
	"database/sql"
	"encoding/json"
	"errors"

	"portal/bff/internal/models"
)

func readIntent(tx *sql.Tx, actor, key string, fingerprint [32]byte) (models.ContentIntent, error) {
	var i models.ContentIntent
	var raw []byte
	err := tx.QueryRow("SELECT intent FROM content_command_intents WHERE actor_id=$1 AND request_key=$2", actor, key).Scan(&raw)
	if err != nil {
		return i, err
	}
	if err = json.Unmarshal(raw, &i); err != nil {
		return i, err
	}
	if i.Fingerprint != fingerprint {
		return i, models.Fail(models.Conflict, "IDEMPOTENCY_KEY_REUSED")
	}
	return i, nil
}

// Lookup resolves only this actor's saved command route before a remote material read.
// PrepareContentIntent still validates the payload fingerprint under its lock.
func (s *Store) FindContentIntent(actor, key string) (models.ContentIntent, bool, error) {
	var i models.ContentIntent
	var raw []byte
	err := s.QueryRow("SELECT intent FROM content_command_intents WHERE actor_id=$1 AND request_key=$2", actor, key).Scan(&raw)
	if errors.Is(err, sql.ErrNoRows) {
		return i, false, nil
	}
	if err != nil {
		return i, false, err
	}
	err = json.Unmarshal(raw, &i)
	return i, err == nil, err
}

// Reserve stable message IDs and bytes before publishing, including across replicas.
func (s *Store) PrepareContentIntent(actor, key string, fingerprint [32]byte, create func() (models.ContentIntent, error)) (models.ContentIntent, error) {
	var i models.ContentIntent
	err := s.locked("content:"+actor+":"+key, func(tx *sql.Tx) error {
		var err error
		i, err = readIntent(tx, actor, key, fingerprint)
		if !errors.Is(err, sql.ErrNoRows) {
			return err
		}
		i, err = create()
		if err != nil {
			return err
		}
		i.Fingerprint = fingerprint
		raw, err := json.Marshal(i)
		if err != nil {
			return err
		}
		_, err = tx.Exec("INSERT INTO content_command_intents(actor_id,request_key,intent) VALUES($1,$2,$3)", actor, key, raw)
		return err
	})
	return i, err
}

// Discard the body only after Kafka ack; retain enough data to replay the receipt.
func (s *Store) AcknowledgeContentIntent(actor, key string, fingerprint [32]byte) error {
	return s.locked("content:"+actor+":"+key, func(tx *sql.Tx) error {
		i, err := readIntent(tx, actor, key, fingerprint)
		if errors.Is(err, sql.ErrNoRows) {
			return models.NotFound()
		}
		if err != nil || i.Acknowledged {
			return err
		}
		i.Acknowledged = true
		i.Payload, i.Topic, i.Key = nil, "", ""
		raw, err := json.Marshal(i)
		if err != nil {
			return err
		}
		_, err = tx.Exec("UPDATE content_command_intents SET intent=$3 WHERE actor_id=$1 AND request_key=$2", actor, key, raw)
		return err
	})
}
