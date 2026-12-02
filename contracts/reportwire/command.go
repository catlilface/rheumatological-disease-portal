// Package reportwire protects immutable reporting commands on the private bus.
package reportwire

import (
	"crypto/aes"
	"crypto/cipher"
	"crypto/ed25519"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"os"
	"strings"
	"time"
)

const Topic = "dev.reporting.commands.v2"
const DocumentsTopic = "dev.documents.artifacts.v2"
const MaxPDF = 512 << 10
const MaxPacket = 900 << 10
const (
	Create = "requestPdf"
	Issue  = "issueDoctorLink"
	Revoke = "revokeDoctorLink"
)

type Command struct {
	ID, Operation, Subject, Session, Action, Report, Share, Result, Origin string
	Version                                                                uint64
	Doctor                                                                 bool
	At                                                                     time.Time
	Spec                                                                   json.RawMessage
	Lines                                                                  []string `json:",omitempty"`
	ObjectKey, Failure                                                     string   `json:",omitempty"`
	Digest                                                                 []byte   `json:",omitempty"`
	Size                                                                   int      `json:",omitempty"`
}
type Key [32]byte

func ReadKey(path string) (key Key, err error) {
	raw, e := os.ReadFile(path)
	if e == nil {
		b, e := hex.DecodeString(strings.TrimSpace(string(raw)))
		if e == nil && len(b) == 32 {
			copy(key[:], b)
			return key, nil
		}
	}
	return key, errors.New("report key unavailable")
}
func (k Key) derive(label string) []byte {
	h := hmac.New(sha256.New, k[:])
	h.Write([]byte("portal.documents.v1/" + label))
	return h.Sum(nil)
}
func (k Key) aead() cipher.AEAD {
	b, _ := aes.NewCipher(k.derive("command"))
	a, _ := cipher.NewGCMWithRandomNonce(b)
	return a
}
func (k Key) Seal(c Command) ([]byte, error) {
	if c.Action == Create && (len(c.Lines) == 0 || len(c.Spec) == 0) {
		return nil, errors.New("missing report snapshot")
	}
	if c.ObjectKey != "" || c.Size != 0 || len(c.Digest) != 0 || c.Failure != "" {
		return nil, errors.New("unexpected artifact metadata")
	}
	return k.seal(Topic, c)
}
func (k Key) SealArtifact(c Command, signer ed25519.PrivateKey) ([]byte, error) {
	if len(c.Lines) != 0 {
		return nil, errors.New("unexpected snapshot")
	}
	packet, e := k.seal(DocumentsTopic, c)
	if e != nil {
		return nil, e
	}
	if len(signer) != ed25519.PrivateKeySize {
		return nil, errors.New("missing artifact signer")
	}
	return append(ed25519.Sign(signer, packet), packet...), nil
}
func (k Key) seal(topic string, c Command) ([]byte, error) {
	size := 0
	for _, l := range c.Lines {
		size += len(l)
	}
	if size > 256<<10 || len(c.Lines) > 16384 {
		return nil, errors.New("snapshot too large")
	}
	p, e := json.Marshal(c)
	if e != nil || len(p) > MaxPacket-32 {
		return nil, errors.New("report command too large")
	}
	return k.aead().Seal(nil, nil, p, []byte(topic+"\x00"+c.ID)), nil
}
func (k Key) Open(id string, p []byte) (c Command, err error) {
	return k.open(Topic, id, p)
}
func (k Key) OpenArtifact(id string, p []byte, verifier ed25519.PublicKey) (Command, error) {
	if len(p) <= ed25519.SignatureSize || len(p) > MaxPacket+ed25519.SignatureSize || len(verifier) != ed25519.PublicKeySize || !ed25519.Verify(verifier, p[ed25519.SignatureSize:], p[:ed25519.SignatureSize]) {
		return Command{}, errors.New("untrusted artifact producer")
	}
	return k.open(DocumentsTopic, id, p[ed25519.SignatureSize:])
}
func (k Key) open(topic, id string, p []byte) (c Command, err error) {
	if len(p) > MaxPacket || len(p) < 28 {
		return c, errors.New("invalid report command")
	}
	plain, e := k.aead().Open(nil, nil, p, []byte(topic+"\x00"+id))
	if e != nil || json.Unmarshal(plain, &c) != nil || c.ID != id {
		return Command{}, errors.New("invalid report command")
	}
	return c, nil
}

// Grant IDs are random UUIDv7s. Possession of an ID does not imply possession of the MAC.
func (k Key) GrantToken(id string) string {
	h := hmac.New(sha256.New, k.derive("doctor-share"))
	h.Write([]byte(id))
	return id + "." + base64.RawURLEncoding.EncodeToString(h.Sum(nil))
}
func (k Key) VerifyGrant(token string) (string, bool) {
	id, _, ok := strings.Cut(token, ".")
	return id, ok && len(id) == 36 && hmac.Equal([]byte(token), []byte(k.GrantToken(id)))
}
