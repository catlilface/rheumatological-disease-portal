// Reporting runs separately from the Documents read service and cannot connect to mis_files.
package main

import (
	"context"
	"database/sql"
	"errors"
	"log"
	"net"
	"net/http"
	"os"
	"os/signal"
	"strings"
	"syscall"
	"time"

	_ "github.com/jackc/pgx/v5/stdlib"
	"github.com/twmb/franz-go/pkg/kgo"
	"google.golang.org/grpc"
	"google.golang.org/grpc/health"
	pb "google.golang.org/grpc/health/grpc_health_v1"
	"portal/documents/cmd/config"
	"portal/documents/internal/iam"
	"portal/documents/internal/storage"
	wire "portal/reportwire"
)

func run(ctx context.Context) error {
	cfg, e := config.Reporting()
	if e != nil {
		return e
	}
	db, e := sql.Open("pgx", cfg.Database)
	if e != nil {
		return e
	}
	defer db.Close()
	var ready bool
	if e = db.QueryRowContext(ctx, "SELECT EXISTS(SELECT FROM information_schema.columns WHERE table_name='report_jobs' AND column_name='delivered_at')").Scan(&ready); e != nil || !ready {
		return errors.New("reporting migrations unavailable")
	}
	input, e := wire.ReadKey("/run/snapshot-auth/key")
	if e != nil {
		return e
	}
	output, e := wire.ReadKey("/run/report-auth/key")
	if e != nil {
		return e
	}
	auth, conn, e := iam.Dial(cfg.IAM, cfg.IAMName, "/run/reporting-tls")
	if e != nil {
		return e
	}
	defer conn.Close()
	k, e := kgo.NewClient(kgo.SeedBrokers(strings.Split(os.Getenv("REPORT_BROKERS"), ",")...), kgo.ConsumerGroup("reporting-v2"), kgo.ConsumeTopics(wire.Topic), kgo.AllowAutoTopicCreation(), kgo.DisableAutoCommit())
	if e != nil {
		return e
	}
	defer k.Close()
	signer, e := wire.ReadSigner("/run/artifact-signing/private.pem")
	if e != nil {
		return e
	}
	w := storage.Reporting{DB: db, Signer: signer, Input: input, Output: output, Authority: auth, Filer: storage.Seaweed{Base: cfg.Filer, HTTP: &http.Client{Timeout: 4 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}}, Publish: func(ctx context.Context, id string, p []byte) error {
		return k.ProduceSync(ctx, &kgo.Record{Topic: wire.DocumentsTopic, Key: []byte(id), Value: p}).FirstErr()
	}}
	ln, e := net.Listen("tcp", ":50051")
	if e != nil {
		return e
	}
	server := grpc.NewServer()
	pb.RegisterHealthServer(server, health.NewServer())
	go server.Serve(ln)
	defer server.Stop()
	done := make(chan struct{})
	go func() { defer close(done); w.Run(ctx) }()
	storage.Consume(ctx, k, w.Apply)
	<-done
	return nil
}
func main() {
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	if e := run(ctx); e != nil {
		log.Fatal(e)
	}
}
