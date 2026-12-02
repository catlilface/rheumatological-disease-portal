package content

import (
	"encoding/hex"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestCommandSignatureCrossLanguageVector(t *testing.T) {
	key := make([]byte, 32)
	for i := range key {
		key[i] = byte(i)
	}
	signature := commandSignature(key, "dev.content.commands.v1", []byte("knowledge_article:fixture"),
		[]byte{0, 1, 255}, []byte(`{"id":"test"}`))
	if got := hex.EncodeToString(signature); got != "648ee5063cec37fca793f37b83c7d8cbd7e311eec19b610e2eb82624765657b7" {
		t.Fatalf("signature protocol mismatch: %s", got)
	}
}

func TestReadCommandKeyRequiresValidPrivateKeyFile(t *testing.T) {
	path := filepath.Join(t.TempDir(), "key")
	if _, err := ReadCommandKey(path); err == nil {
		t.Fatal("missing key accepted")
	}
	for _, text := range []string{"", "private-secret-value", strings.Repeat("00", 31), strings.Repeat("00", 33), strings.Repeat("gg", 32)} {
		if err := os.WriteFile(path, []byte(text), 0600); err != nil {
			t.Fatal(err)
		}
		if _, err := ReadCommandKey(path); err == nil || (text != "" && strings.Contains(err.Error(), text)) {
			t.Fatal("invalid key accepted or leaked in error")
		}
	}
	if err := os.WriteFile(path, []byte(strings.Repeat("01", 32)+"\n"), 0600); err != nil {
		t.Fatal(err)
	}
	key, err := ReadCommandKey(path)
	if err != nil || len(key) != 32 || key[0] != 1 {
		t.Fatal("valid key rejected")
	}
}
