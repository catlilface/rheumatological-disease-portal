package app

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"database/sql"
	"errors"
	"github.com/twmb/franz-go/pkg/kgo"
	"net"
	"net/http"
	"os"
	"path/filepath"
	reportpb "portal/documents/internal/gen/reportv1"
	wire "portal/reportwire"
	"strings"
	"time"

	_ "github.com/jackc/pgx/v5/stdlib"
	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials"
	"google.golang.org/grpc/health"
	healthpb "google.golang.org/grpc/health/grpc_health_v1"

	"portal/documents/cmd/config"
	"portal/documents/internal/documents"
	pb "portal/documents/internal/gen/filesv1"
	"portal/documents/internal/iam"
	"portal/documents/internal/rpc"
	"portal/documents/internal/screening"
	"portal/documents/internal/storage"
)

const (
	shutdownTimeout    = 5 * time.Second
	filerHeaderTimeout = 5 * time.Second
)

func Run(ctx context.Context, cfg config.Settings) error {
	db, err := sql.Open("pgx", cfg.Database)
	if err != nil {
		return errors.New("invalid Documents database configuration")
	}
	defer db.Close()
	check, cancel := context.WithTimeout(ctx, shutdownTimeout)
	var ready bool
	err = db.QueryRowContext(check, "SELECT to_regclass('public.stored_files') IS NOT NULL AND to_regclass('public.report_exports') IS NOT NULL AND NOT EXISTS(SELECT FROM information_schema.columns WHERE table_schema='public' AND table_name='report_exports' AND column_name='pdf')").Scan(&ready)
	cancel()
	if err != nil || !ready {
		return errors.New("Documents database unavailable or migrations missing")
	}
	authority, iamConn, err := iam.Dial(cfg.IAM, cfg.IAMName, cfg.TLSDir)
	if err != nil {
		return err
	}
	defer iamConn.Close()
	_, screeningConn, err := iam.Dial(cfg.Screening, cfg.ScreeningName, cfg.TLSDir)
	if err != nil {
		return err
	}
	defer screeningConn.Close()
	creds, err := serverCredentials(cfg.TLSDir)
	if err != nil {
		return err
	}
	listener, err := net.Listen("tcp", cfg.Listen)
	if err != nil {
		return err
	}
	defer listener.Close()
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.ResponseHeaderTimeout = filerHeaderTimeout
	defer transport.CloseIdleConnections()
	httpClient := &http.Client{
		Transport:     transport,
		CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse },
	}
	service := documents.Service{
		Repository: storage.Postgres{DB: db}, Authority: authority,
		Source: screening.New(screeningConn), Objects: storage.Seaweed{Base: cfg.Filer, HTTP: httpClient},
	}
	if addr := os.Getenv("REPORT_SOURCE_ARCHIVE_ADDR"); addr != "" {
		_, conn, e := iam.Dial(addr, "bff", cfg.TLSDir)
		if e != nil {
			return e
		}
		defer conn.Close()
		service.ReportSource = screening.Archive{RPC: reportpb.NewReportSourcesClient(conn)}
	}
	server := grpc.NewServer(grpc.Creds(creds))
	pb.RegisterFilesQueryServiceServer(server, rpc.Server{Service: service})
	if brokers := os.Getenv("REPORT_BROKERS"); brokers != "" {
		key, e := wire.ReadKey("/run/report-auth/key")
		if e != nil {
			return e
		}
		verifier, e := wire.ReadVerifier("/run/artifact-signing/public.pem")
		if e != nil {
			return e
		}
		k, e := kgo.NewClient(kgo.SeedBrokers(strings.Split(brokers, ",")...), kgo.ConsumerGroup("documents-reports-v1"), kgo.ConsumeTopics(wire.DocumentsTopic), kgo.AllowAutoTopicCreation(), kgo.DisableAutoCommit())
		if e != nil {
			return e
		}
		defer k.Close()
		work, stop := context.WithCancel(ctx)
		done := make(chan struct{})
		go func() {
			defer close(done)
			storage.Consume(work, k, storage.Worker{Postgres: storage.Postgres{DB: db}, Authority: authority, Key: key, Verifier: verifier}.Apply)
		}()
		defer func() { stop(); <-done }()
		reportpb.RegisterReportDocumentsServer(server, rpc.Reports{Service: service, DB: db, Owner: authority, Key: key})
	}
	healthServer := health.NewServer()
	healthpb.RegisterHealthServer(server, healthServer)
	healthServer.SetServingStatus("", healthpb.HealthCheckResponse_SERVING)

	done := make(chan struct{})
	go func() {
		select {
		case <-ctx.Done():
			healthServer.Shutdown()
			timer := time.AfterFunc(shutdownTimeout, server.Stop)
			server.GracefulStop()
			timer.Stop()
		case <-done:
		}
	}()
	defer close(done)
	err = server.Serve(listener)
	if errors.Is(err, grpc.ErrServerStopped) {
		return nil
	}
	return err
}

func serverCredentials(dir string) (credentials.TransportCredentials, error) {
	pair, err := tls.LoadX509KeyPair(filepath.Join(dir, "tls.crt"), filepath.Join(dir, "tls.key"))
	if err != nil {
		return nil, err
	}
	data, err := os.ReadFile(filepath.Join(dir, "ca.crt"))
	if err != nil {
		return nil, err
	}
	ca := x509.NewCertPool()
	if !ca.AppendCertsFromPEM(data) {
		return nil, errors.New("invalid Documents client CA")
	}
	return credentials.NewTLS(&tls.Config{
		MinVersion: tls.VersionTLS12, Certificates: []tls.Certificate{pair},
		ClientAuth: tls.RequireAndVerifyClientCert, ClientCAs: ca,
	}), nil
}
