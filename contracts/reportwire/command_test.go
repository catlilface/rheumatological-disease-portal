package reportwire

import (
	"bytes"
	"testing"
)

func TestCommandAndGrantBindings(t *testing.T) {
	k := Key{1}
	c := Command{ID: "id", Subject: "subject", Lines: []string{"synthetic confidential snapshot"}}
	b, e := k.Seal(c)
	if e != nil {
		t.Fatal(e)
	}
	if bytes.Contains(b, []byte(c.Lines[0])) {
		t.Fatal("plaintext snapshot")
	}
	v, e := k.Open(c.ID, b)
	if e != nil || v.Lines[0] != c.Lines[0] {
		t.Fatal("roundtrip")
	}
	if _, e = k.Open("different", b); e == nil {
		t.Fatal("unbound command ID")
	}
	b[len(b)-1] ^= 1
	if _, e = k.Open(c.ID, b); e == nil {
		t.Fatal("unauthenticated payload")
	}
	id := "01980000-0000-7000-8000-000000000001"
	token := k.GrantToken(id)
	if actual, ok := k.VerifyGrant(token); !ok || actual != id {
		t.Fatal("grant roundtrip")
	}
	if _, ok := (Key{2}).VerifyGrant(token); ok {
		t.Fatal("wrong key")
	}
	if _, ok := k.VerifyGrant(id); ok {
		t.Fatal("grant ID accepted without capability")
	}
}
