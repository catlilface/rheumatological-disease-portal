package content

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"os"
	"strings"
)

const CommandSignatureHeader = "mis-content-signature"

// ReadCommandKey loads a private 256-bit deployment key, never a browser token.
func ReadCommandKey(path string) ([]byte, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, errors.New("Content command authentication key is unavailable")
	}
	key, err := hex.DecodeString(strings.TrimSpace(string(raw)))
	if err != nil || len(key) != 32 {
		return nil, errors.New("Content command authentication key is invalid")
	}
	return key, nil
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
