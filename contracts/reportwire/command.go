// Package reportwire protects immutable reporting commands on the private bus.
package reportwire

import (
	"crypto/aes"
	"crypto/cipher"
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

const Topic = "dev.documents.commands.v1"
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
	PDF                                                                    []byte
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
	p, e := json.Marshal(c)
	if e != nil || len(p) > MaxPacket-32 || len(c.PDF) > MaxPDF {
		return nil, errors.New("report command too large")
	}
	return k.aead().Seal(nil, nil, p, []byte(Topic+"\x00"+c.ID)), nil
}
func (k Key) Open(id string, p []byte) (c Command, err error) {
	if len(p) > MaxPacket || len(p) < 28 {
		return c, errors.New("invalid report command")
	}
	plain, e := k.aead().Open(nil, nil, p, []byte(Topic+"\x00"+id))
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
