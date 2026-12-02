// Package cabinet connects the HTTP facade to the private cabinet owner.
package cabinet

import (
	"context"
	"crypto/aes"
	"crypto/cipher"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"errors"
	"github.com/google/uuid"
	"github.com/twmb/franz-go/pkg/kgo"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"
	"os"
	"path/filepath"
	pb "portal/bff/internal/gen/cabinetv1"
	"portal/bff/internal/models"
	"portal/bff/internal/service"
	"portal/bff/pkg/idempotency"
	"time"
)

const Topic = "dev.cabinet.commands.v1"

type Command struct {
	Subject, Session, Key, Action, Target, ID, Operation string
	Issued                                               time.Time
	Fingerprint                                          idempotency.Fingerprint
	Body                                                 json.RawMessage
}

func uid() string { return uuid.Must(uuid.NewV7()).String() }
func envelope(key []byte) (cipher.AEAD, error) {
	if len(key) != 32 {
		return nil, errors.New("invalid cabinet command key")
	}
	b, e := aes.NewCipher(key)
	if e != nil {
		return nil, e
	}
	return cipher.NewGCMWithRandomNonce(b)
}
func routing(subject string) []byte { k := sha256.Sum256([]byte(subject)); return k[:] }
func aad(r *kgo.Record) []byte {
	return append([]byte("cabinet-command-v1\x00"+r.Topic+"\x00"), r.Key...)
}
func tlsConfig(dir string) (*tls.Config, error) {
	crt, e := tls.LoadX509KeyPair(filepath.Join(dir, "tls.crt"), filepath.Join(dir, "tls.key"))
	if e != nil {
		return nil, e
	}
	pem, e := os.ReadFile(filepath.Join(dir, "ca.crt"))
	if e != nil {
		return nil, e
	}
	pool := x509.NewCertPool()
	if !pool.AppendCertsFromPEM(pem) {
		return nil, errors.New("invalid cabinet CA")
	}
	return &tls.Config{MinVersion: tls.VersionTLS13, RootCAs: pool, ClientCAs: pool, Certificates: []tls.Certificate{crt}}, nil
}

type Client struct {
	conn    *grpc.ClientConn
	queries pb.CabinetQueriesClient
	kafka   *kgo.Client
	seal    cipher.AEAD
}

func Dial(addr, dir, broker string, key []byte) (*Client, error) {
	a, e := envelope(key)
	if e != nil {
		return nil, e
	}
	cfg, e := tlsConfig(dir)
	if e != nil {
		return nil, e
	}
	k, e := kgo.NewClient(kgo.SeedBrokers(broker), kgo.AllowAutoTopicCreation(), kgo.RequiredAcks(kgo.AllISRAcks()))
	if e != nil {
		return nil, e
	}
	conn, e := grpc.NewClient(addr, grpc.WithTransportCredentials(credentials.NewTLS(cfg)))
	if e != nil {
		k.Close()
		return nil, e
	}
	return &Client{conn, pb.NewCabinetQueriesClient(conn), k, a}, nil
}
func (c *Client) Close() { c.kafka.Close(); c.conn.Close() }
func unavailable() error { return models.Fail(models.Unavailable, "CABINET_UNAVAILABLE") }
func (c *Client) Read(ctx context.Context, l *service.Login, q *pb.CabinetQuery) (json.RawMessage, error) {
	if c == nil {
		return nil, unavailable()
	}
	q.SessionId = l.SessionID
	view, err := c.queries.Read(metadata.AppendToOutgoingContext(ctx, "authorization", "Bearer "+l.Access), q)
	if err != nil {
		switch status.Code(err) {
		case codes.NotFound:
			return nil, models.NotFound()
		case codes.AlreadyExists:
			return nil, models.Fail(models.Conflict, "IDEMPOTENCY_KEY_REUSED")
		case codes.InvalidArgument:
			return nil, models.Fail(models.Invalid, "INVALID_DATE_RANGE")
		case codes.PermissionDenied:
			return nil, models.Fail(models.Forbidden, "CONSENT_REQUIRED")
		case codes.Unauthenticated:
			return nil, models.Fail(models.Unauthenticated, "SESSION_REQUIRED")
		default:
			return nil, unavailable()
		}
	}
	if !json.Valid(view.Json) {
		return nil, unavailable()
	}
	return json.RawMessage(view.Json), nil
}
func (c *Client) Submit(ctx context.Context, l *service.Login, key, action, target string, fp idempotency.Fingerprint, body json.RawMessage) (models.OperationKey, error) {
	// The unique (subject,key) in PostgreSQL is authoritative even when two
	// producers race. Only return the owner's actual committed operation ID.
	lookup := func() (models.OperationKey, error) {
		data, e := c.Read(ctx, l, &pb.CabinetQuery{Action: "lookupReceipt", Target: key, Fingerprint: fp[:]})
		if e != nil {
			return models.OperationKey{}, e
		}
		var id string
		if json.Unmarshal(data, &id) != nil {
			return models.OperationKey{}, unavailable()
		}
		return models.OperationKey{Actor: l.Actor.ID, Owner: "cabinet", ID: id}, nil
	}
	missing := func(e error) bool { var p *models.Problem; return errors.As(e, &p) && p.Kind == models.Missing }
	if result, e := lookup(); !missing(e) {
		return result, e
	}
	cmd := Command{Subject: l.Actor.ID, Session: l.SessionID, Key: key, Action: action, Target: target,
		ID: uid(), Operation: uid(), Issued: time.Now().UTC(), Fingerprint: fp, Body: body}
	raw, e := json.Marshal(cmd)
	if e != nil {
		return models.OperationKey{}, e
	}
	r := &kgo.Record{Topic: Topic, Key: routing(cmd.Subject)}
	r.Value = c.seal.Seal(nil, nil, raw, aad(r))
	if e = c.kafka.ProduceSync(ctx, r).FirstErr(); e != nil {
		return models.OperationKey{}, unavailable()
	}
	timer := time.NewTicker(100 * time.Millisecond)
	defer timer.Stop()
	for {
		select {
		case <-ctx.Done():
			return models.OperationKey{}, unavailable()
		case <-timer.C:
			if result, e := lookup(); !missing(e) {
				return result, e
			}
		}
	}
}
