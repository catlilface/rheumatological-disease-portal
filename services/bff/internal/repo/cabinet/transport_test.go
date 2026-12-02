package cabinet

import (
	"bytes"
	"encoding/json"
	"github.com/twmb/franz-go/pkg/kgo"
	"testing"
	"time"
)

func TestCommandRequiresAuthenticEnvelopeBeforeDispatch(t *testing.T) {
	key := bytes.Repeat([]byte{1}, 32)
	a, e := envelope(key)
	if e != nil {
		t.Fatal(e)
	}
	m := Command{Subject: uid(), Session: uid(), ID: uid(), Operation: uid(), Key: uid(), Action: "createDiaryEntry", Issued: time.Now(), Body: json.RawMessage(`{"notes":"private fixture"}`)}
	raw, _ := json.Marshal(m)
	r := &kgo.Record{Topic: Topic, Key: routing(m.Subject)}
	r.Value = a.Seal(nil, nil, raw, aad(r))
	if bytes.Contains(r.Value, []byte("private fixture")) {
		t.Fatal("plaintext in record")
	}
	if got, ok := unpack(a, r); !ok || got.Operation != m.Operation {
		t.Fatal("authentic record rejected")
	}
	other, _ := envelope(bytes.Repeat([]byte{2}, 32))
	if _, ok := unpack(other, r); ok {
		t.Fatal("mismatched producer key accepted")
	}
	r.Key = routing(uid())
	if _, ok := unpack(a, r); ok {
		t.Fatal("route mismatch accepted")
	}
	r.Value = raw
	if _, ok := unpack(a, r); ok {
		t.Fatal("unsigned record accepted")
	}
}
