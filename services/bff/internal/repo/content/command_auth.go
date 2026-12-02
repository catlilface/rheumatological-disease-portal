package content

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/binary"

	"portal/bff/pkg/credentials"
)

const CommandSignatureHeader = "mis-content-signature"

// ReadCommandKey loads a private 256-bit deployment key, never a browser token.
func ReadCommandKey(path string) ([]byte, error) {
	return credentials.ReadCommandKey(path)
}

func commandSignature(secret []byte, topic string, key, payload, metadata []byte) []byte {
	digest := hmac.New(sha256.New, secret)
	digest.Write([]byte("rheuma.content-command.v1\x00"))
	var length [8]byte
	for _, part := range [][]byte{[]byte(topic), key, payload, metadata} {
		binary.BigEndian.PutUint64(length[:], uint64(len(part)))
		digest.Write(length[:])
		digest.Write(part)
	}
	return digest.Sum(nil)
}
