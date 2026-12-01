package models

// ContentIntent is durable transport state, not the outcome owned by Content.
// Payload contains actor/session IDs, never access or refresh credentials.
// After Kafka acknowledgement only identity, fingerprint and receipt metadata
// remain; old journal entries without Acknowledged are retried as pending.
type ContentIntent struct {
	Fingerprint                        [32]byte
	CommandID, OperationID, Topic, Key string
	Payload, Header                    []byte
	Acknowledged                       bool
}
