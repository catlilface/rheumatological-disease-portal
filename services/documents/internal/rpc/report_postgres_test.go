package rpc

import (
	"context"
	"crypto/ed25519"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"database/sql"
	"errors"
	"github.com/google/uuid"
	"github.com/jackc/pgx/v5/pgconn"
	_ "github.com/jackc/pgx/v5/stdlib"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials"
	"google.golang.org/grpc/peer"
	"google.golang.org/grpc/status"
	"io"
	"os"
	"portal/documents/internal/documents"
	pb "portal/documents/internal/gen/reportv1"
	"portal/documents/internal/storage"
	wire "portal/reportwire"
	"strings"
	"testing"
	"time"
)

type testReportObject struct{}

func (testReportObject) Open(context.Context, string) (io.ReadCloser, error) {
	return io.NopCloser(strings.NewReader("%PDF-test")), nil
}

type reportPolicy struct {
	allow      bool
	generation int64
	checkOwner func()
}

func (p *reportPolicy) ReportCommand(context.Context, wire.Command) (time.Time, int64, error) {
	lease, err := p.decision()
	return lease, p.generation, err
}
func (p *reportPolicy) ShareOwner(_ context.Context, _ string, _ string, _ string, generation int64) (time.Time, error) {
	if p.checkOwner != nil {
		p.checkOwner()
	}
	if generation != p.generation {
		return time.Time{}, documents.ErrDenied
	}
	return p.decision()
}
func (p *reportPolicy) decision() (time.Time, error) {
	if !p.allow {
		return time.Time{}, documents.ErrDenied
	}
	return time.Now().Add(time.Second), nil
}
func TestPGReportLifecycle(t *testing.T) {
	dsn := os.Getenv("DOCUMENTS_TEST_DATABASE_URL")
	if dsn == "" {
		t.Skip("requires disposable migrated database")
	}
	db, e := sql.Open("pgx", dsn)
	if e != nil {
		t.Fatal(e)
	}
	defer db.Close()
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	cert := &x509.Certificate{Subject: pkix.Name{CommonName: "bff"}}
	ctx = peer.NewContext(ctx, &peer.Peer{AuthInfo: credentials.TLSInfo{State: tls.ConnectionState{VerifiedChains: [][]*x509.Certificate{{cert}}, PeerCertificates: []*x509.Certificate{cert}}}})
	p := &reportPolicy{allow: true, generation: 1}
	var key wire.Key
	key[0] = 1
	pub, priv, e := ed25519.GenerateKey(nil)
	if e != nil {
		t.Fatal(e)
	}
	w := storage.Worker{Postgres: storage.Postgres{DB: db}, Authority: p, Key: key, Verifier: pub}
	s := Reports{DB: db, Key: key, Owner: p, Service: documents.Service{Objects: testReportObject{}}}
	id := func() string { return uuid.Must(uuid.NewV7()).String() }
	digest := sha256.Sum256([]byte("%PDF-test"))
	cmd := wire.Command{Subject: id(), Session: id(), Report: id(), Doctor: true, Origin: "https://localhost", At: time.Now(), Size: 9, Digest: digest[:], Spec: []byte(`{"kind":"doctor"}`)}
	cmd.ObjectKey = "report/" + cmd.Report
	apply := func(action string, rejected bool) {
		t.Helper()
		cmd.Action, cmd.ID, cmd.Operation = action, id(), id()
		packet, e := key.SealArtifact(cmd, priv)
		if e != nil {
			t.Fatal(e)
		}
		for range 2 {
			if e = w.Apply(ctx, cmd.ID, packet); e != nil {
				t.Fatal(action, e)
			}
		}
		var got bool
		if e = db.QueryRowContext(ctx, "SELECT failure_code IS NOT NULL FROM report_operations WHERE id=$1", cmd.Operation).Scan(&got); e != nil || got != rejected {
			t.Fatal(action, got, e)
		}
	}
	apply(wire.Create, false)
	cmd.Share = id()
	cmd.Digest = nil
	cmd.Size = 0
	cmd.ObjectKey = ""
	cmd.Spec = nil
	apply(wire.Issue, false)
	req := &pb.RedeemRequest{Token: key.GrantToken(cmd.Share)}
	read := func(want codes.Code) {
		t.Helper()
		out, e := s.Redeem(ctx, req)
		if status.Code(e) != want || want == codes.OK && (out.ReportId != cmd.Report || string(out.Pdf) != "%PDF-test") {
			t.Fatal("redeem", status.Code(e), "want", want)
		}
	}
	read(codes.OK)
	p.allow = false
	read(codes.FailedPrecondition)
	apply(wire.Issue, true)
	p.allow = true
	other := cmd.Subject
	cmd.Subject = id()
	apply(wire.Revoke, true)
	cmd.Subject = other
	read(codes.OK)
	// A redemption that owns the share lock cannot race past a committed revoke.
	entered, release, finished := make(chan struct{}), make(chan struct{}), make(chan error, 1)
	p.checkOwner = func() { close(entered); <-release }
	go func() { _, err := s.Redeem(ctx, req); finished <- err }()
	select {
	case <-entered:
	case <-time.After(2 * time.Second):
		t.Fatal("redemption never reached IAM")
	}
	conn, err := db.Conn(ctx)
	if err != nil {
		t.Fatal(err)
	}
	tx, err := conn.BeginTx(ctx, nil)
	if err != nil {
		t.Fatal(err)
	}
	_, err = tx.ExecContext(ctx, "SELECT id FROM report_doctor_shares WHERE id=$1 FOR UPDATE NOWAIT", cmd.Share)
	tx.Rollback()
	conn.Close()
	close(release)
	var lockErr *pgconn.PgError
	if !errors.As(err, &lockErr) || lockErr.Code != "55P03" {
		t.Fatal("grant was not locked during IAM check")
	}
	if err = <-finished; err != nil {
		t.Fatal(err)
	}
	p.checkOwner = nil
	p.generation++
	read(codes.FailedPrecondition)
	cmd.Share = id()
	apply(wire.Issue, false)
	req.Token = key.GrantToken(cmd.Share)
	read(codes.OK)
	apply(wire.Revoke, false)
	read(codes.FailedPrecondition)
	cmd.Share = id()
	apply(wire.Issue, false)
	req.Token = key.GrantToken(cmd.Share)
	if _, e = db.ExecContext(ctx, "UPDATE report_doctor_shares SET issued_at=now()-interval '2 days',expires_at=now() WHERE id=$1", cmd.Share); e != nil {
		t.Fatal(e)
	}
	read(codes.FailedPrecondition)
	req.Token += "x"
	read(codes.NotFound)
}
