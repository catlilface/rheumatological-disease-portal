package credentials

import (
	"encoding/hex"
	"errors"
	"os"
	"strings"
)

// ReadCommandKey loads one service-specific 256-bit key, never a browser token.
func ReadCommandKey(path string) ([]byte, error) {
	raw, err := os.ReadFile(path)
	if err != nil {
		return nil, errors.New("command authentication key unavailable")
	}
	key, err := hex.DecodeString(strings.TrimSpace(string(raw)))
	if err != nil || len(key) != 32 {
		return nil, errors.New("invalid command authentication key")
	}
	return key, nil
}
