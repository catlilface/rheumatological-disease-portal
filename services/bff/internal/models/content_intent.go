package models

// ContentIntent is durable transport state, not the outcome owned by Content.
// Payload contains actor/session IDs, never access or refresh credentials.
type ContentIntent struct {
	Fingerprint                        [32]byte
	CommandID, OperationID, Topic, Key string
	Payload, Header                    []byte
}
