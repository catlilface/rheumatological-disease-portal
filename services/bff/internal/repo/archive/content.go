package archive

import (
	"encoding/json"

	bolt "go.etcd.io/bbolt"
	"portal/bff/internal/models"
)

// PrepareContentIntent commits stable IDs/payload before any network attempt.
func (s *Store) PrepareContentIntent(actor, key string, fingerprint [32]byte, create func() (models.ContentIntent, error)) (models.ContentIntent, error) {
	var intent models.ContentIntent
	err := s.Update(func(tx *bolt.Tx) error {
		bucket := "content-intents/" + actor
		if data := get(tx, bucket, []byte(key)); data != nil {
			if err := json.Unmarshal(data, &intent); err != nil {
				return err
			}
			if intent.Fingerprint != fingerprint {
				return models.Fail(models.Conflict, "IDEMPOTENCY_KEY_REUSED")
			}
			return nil
		}
		var err error
		intent, err = create()
		if err != nil {
			return err
		}
		intent.Fingerprint = fingerprint
		return put(tx, bucket, []byte(key), intent)
	})
	return intent, err
}

// AcknowledgeContentIntent frees the command body only after a Kafka ack.
// Header retains the bounded delivery metadata needed to replay the receipt.
func (s *Store) AcknowledgeContentIntent(actor, key string, fingerprint [32]byte) error {
	return s.Update(func(tx *bolt.Tx) error {
		bucket := "content-intents/" + actor
		data := get(tx, bucket, []byte(key))
		if data == nil {
			return models.NotFound()
		}
		var intent models.ContentIntent
		if err := json.Unmarshal(data, &intent); err != nil {
			return err
		}
		if intent.Fingerprint != fingerprint {
			return models.Fail(models.Conflict, "IDEMPOTENCY_KEY_REUSED")
		}
		if intent.Acknowledged {
			return nil
		}
		intent.Acknowledged = true
		intent.Payload, intent.Topic, intent.Key = nil, "", ""
		return put(tx, bucket, []byte(key), intent)
	})
}
