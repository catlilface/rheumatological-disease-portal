package reportwire

import (
	"crypto/ed25519"
	"crypto/x509"
	"encoding/pem"
	"errors"
	"os"
)

// The Documents reader can decrypt a handoff, but only Reporting can sign it.
func signingDER(path string) ([]byte, error) {
	data, e := os.ReadFile(path)
	if e != nil {
		return nil, e
	}
	p, _ := pem.Decode(data)
	if p == nil {
		return nil, errors.New("invalid artifact signing material")
	}
	return p.Bytes, nil
}
func ReadSigner(path string) (ed25519.PrivateKey, error) {
	der, e := signingDER(path)
	if e != nil {
		return nil, e
	}
	key, e := x509.ParsePKCS8PrivateKey(der)
	v, ok := key.(ed25519.PrivateKey)
	if e != nil || !ok {
		return nil, errors.New("invalid artifact signing key")
	}
	return v, nil
}
func ReadVerifier(path string) (ed25519.PublicKey, error) {
	der, e := signingDER(path)
	if e != nil {
		return nil, e
	}
	key, e := x509.ParsePKIXPublicKey(der)
	v, ok := key.(ed25519.PublicKey)
	if e != nil || !ok {
		return nil, errors.New("invalid artifact verification key")
	}
	return v, nil
}
