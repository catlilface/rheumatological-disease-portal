package rpc

import (
	"context"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"

	"portal/documents/internal/documents"
	common "portal/documents/internal/gen/commonv1"
	pb "portal/documents/internal/gen/filesv1"
	"portal/documents/internal/storage"
)

type policy struct {
	doc         documents.Document
	live        atomic.Bool
	grantExpiry time.Time
}

func (p *policy) Lookup(context.Context, string, string) (documents.Document, documents.Grant, error) {
	return p.doc, documents.Grant{ExpiresAt: p.grantExpiry}, nil
}

func (p *policy) Check(_ context.Context, actor documents.Actor, doc documents.Document, _ string) (time.Time, error) {
	if !p.live.Load() || actor.Token != "synthetic" || actor.SubjectID != doc.OwnerID {
		return time.Time{}, documents.ErrDenied
	}
	return time.Now().Add(5 * time.Second), nil
}

func (*policy) Available(context.Context, documents.Actor, string, uint64) (bool, error) {
	return true, nil
}

func TestDocumentsGRPC(t *testing.T) {
	secrets := t.TempDir()
	cmd := exec.Command("sh", "../../../../infra/db/prepare-iam.sh")
	cmd.Env = append(os.Environ(), "MIS_SECRET_DIR="+secrets, "MIS_DOCUMENTS_TLS=true")
	if output, err := cmd.CombinedOutput(); err != nil {
		t.Fatalf("generate test TLS credentials: %v\n%s", err, output)
	}
	tlsDir := filepath.Join(secrets, "portal-tls-v2")
	pair := func(name string) tls.Certificate {
		t.Helper()
		cert, err := tls.LoadX509KeyPair(filepath.Join(tlsDir, name, "tls.crt"), filepath.Join(tlsDir, name, "tls.key"))
		if err != nil {
			t.Fatal(err)
		}
		return cert
	}
	cert, err := os.ReadFile(filepath.Join(tlsDir, "documents", "ca.crt"))
	if err != nil {
		t.Fatal(err)
	}
	ca := x509.NewCertPool()
	if !ca.AppendCertsFromPEM(cert) {
		t.Fatal("invalid test CA")
	}

	content := strings.Repeat("x", 65537)
	var reads atomic.Int32
	var corrupted atomic.Bool
	var truncated atomic.Bool
	var missing atomic.Bool
	filer := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		reads.Add(1)
		if missing.Load() || r.URL.Path != "/reports/result.pdf" {
			http.NotFound(w, r)
			return
		}
		payload := content
		if corrupted.Load() {
			payload = "y" + content[1:]
		}
		if truncated.Load() {
			payload = payload[:len(payload)/2]
		}
		_, _ = io.WriteString(w, payload)
	}))
	defer filer.Close()
	filerURL, err := url.Parse(filer.URL)
	if err != nil {
		t.Fatal(err)
	}
	p := &policy{doc: documents.Document{
		ID: "file", OwnerID: "owner", ObjectKey: "reports/result.pdf", ResultID: "result",
		ResultVersion: 2, Size: int64(len(content)), SHA256: sha256.Sum256([]byte(content)), CreatedAt: time.Now(),
	}, grantExpiry: time.Now().Add(time.Minute)}
	p.live.Store(true)
	server := grpc.NewServer(grpc.Creds(credentials.NewTLS(&tls.Config{
		Certificates: []tls.Certificate{pair("documents")}, ClientAuth: tls.RequireAndVerifyClientCert,
		ClientCAs: ca, MinVersion: tls.VersionTLS12,
	})))
	pb.RegisterFilesQueryServiceServer(server, Server{Service: documents.Service{
		Repository: p, Authority: p, Source: p, Objects: storage.Seaweed{Base: filerURL, HTTP: filer.Client()},
	}})
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(server.Stop)
	go server.Serve(listener)
	conn, err := grpc.NewClient(listener.Addr().String(), grpc.WithTransportCredentials(credentials.NewTLS(&tls.Config{
		Certificates: []tls.Certificate{pair("bff")}, RootCAs: ca, ServerName: "documents", MinVersion: tls.VersionTLS12,
	})))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = conn.Close() })
	client := pb.NewFilesQueryServiceClient(conn)
	ctx, cancel := context.WithTimeout(context.Background(), 10*time.Second)
	defer cancel()
	ctx = metadata.AppendToOutgoingContext(ctx, "authorization", "Bearer synthetic")
	request := &pb.DownloadFileRequest{FileId: "file", Context: &common.RequestContext{
		Actor: &common.ActorContext{SubjectId: "owner", SessionId: "session"},
	}}
	stream, err := client.DownloadFile(ctx, request)
	if err != nil {
		t.Fatal(err)
	}
	first, err := stream.Recv()
	if err != nil || first.GetMetadata().GetSizeBytes() != uint64(len(content)) {
		t.Fatalf("metadata frame missing: %v", err)
	}
	var actual strings.Builder
	for {
		frame, err := stream.Recv()
		if err == io.EOF {
			break
		}
		if err != nil || len(frame.GetData()) == 0 || len(frame.GetData()) > 65536 {
			t.Fatalf("invalid data frame: %v", err)
		}
		actual.Write(frame.GetData())
	}
	if actual.String() != content {
		t.Fatal("incomplete download")
	}
	request.Context.Actor.SubjectId = "other owner"
	stream, err = client.DownloadFile(ctx, request)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := stream.Recv(); status.Code(err) != codes.NotFound || reads.Load() != 1 {
		t.Fatalf("foreign request read storage or returned wrong status: %v", err)
	}
	request.Context.Actor.SubjectId = "owner"
	corrupted.Store(true)
	stream, err = client.DownloadFile(ctx, request)
	if err != nil {
		t.Fatal(err)
	}
	for {
		if _, err := stream.Recv(); err != nil {
			if status.Code(err) != codes.DataLoss {
				t.Fatalf("same-length corruption returned %v, want DATA_LOSS", err)
			}
			break
		}
	}

	corrupted.Store(false)
	truncated.Store(true)
	stream, err = client.DownloadFile(ctx, request)
	if err != nil {
		t.Fatal(err)
	}
	for {
		if _, err := stream.Recv(); err != nil {
			if status.Code(err) != codes.DataLoss {
				t.Fatalf("truncated object returned %v, want DATA_LOSS", err)
			}
			break
		}
	}

	missing.Store(true)
	if _, err := client.GetFile(ctx, &pb.GetFileRequest{Context: request.Context, FileId: "file"}); err != nil {
		t.Fatalf("expected metadata to remain available: %v", err)
	}
	stream, err = client.DownloadFile(ctx, request)
	if err != nil {
		t.Fatal(err)
	}
	if _, err := stream.Recv(); status.Code(err) != codes.Unavailable {
		t.Fatalf("missing object returned %v, want UNAVAILABLE", err)
	}

	p.live.Store(false)
	if _, err := client.GetFile(ctx, &pb.GetFileRequest{Context: request.Context, FileId: "file"}); status.Code(err) != codes.NotFound {
		t.Fatalf("revoked session accessed metadata: %v", err)
	}
}
