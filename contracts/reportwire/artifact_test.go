package reportwire

import (
	"crypto/ed25519"
	"testing"
)

func TestOnlyReportingCanProduceArtifact(t *testing.T) {
	verifier, signer, e := ed25519.GenerateKey(nil)
	if e != nil {
		t.Fatal(e)
	}
	key := Key{1}
	cmd := Command{ID: "a", ObjectKey: "report/b", Size: 12}
	p, e := key.SealArtifact(cmd, signer)
	if e != nil {
		t.Fatal(e)
	}
	if got, e := key.OpenArtifact(cmd.ID, p, verifier); e != nil || got.ObjectKey != cmd.ObjectKey || got.Size != cmd.Size {
		t.Fatal("handoff roundtrip", e)
	}
	wrong, _, _ := ed25519.GenerateKey(nil)
	if _, e = key.OpenArtifact(cmd.ID, p, wrong); e == nil {
		t.Fatal("wrong reporting identity")
	}
	if _, e = key.OpenArtifact("another", p, verifier); e == nil {
		t.Fatal("unbound handoff")
	}
	p[len(p)-1] ^= 1
	if _, e = key.OpenArtifact(cmd.ID, p, verifier); e == nil {
		t.Fatal("modified handoff")
	}
	cmd.Lines = []string{"synthetic"}
	if _, e = key.SealArtifact(cmd, signer); e == nil {
		t.Fatal("snapshot sent to Documents")
	}
	cmd.ObjectKey, cmd.Size = "", 0
	p, e = key.Seal(cmd)
	if e != nil {
		t.Fatal(e)
	}
	if _, e = key.OpenArtifact(cmd.ID, p, verifier); e == nil {
		t.Fatal("BFF input accepted as handoff")
	}
}
