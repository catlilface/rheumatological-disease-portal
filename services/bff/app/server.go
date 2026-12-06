package app

import (
	"context"
	"errors"
	"flag"
	"log/slog"
	"net"
	"net/http"
	"os"
	"os/signal"
	"syscall"

	"portal/bff/cmd/config"
	"portal/bff/internal/repo/archive"
	cabinetremote "portal/bff/internal/repo/cabinet"
	contentrpc "portal/bff/internal/repo/content"
	"portal/bff/internal/repo/iam"
	"portal/bff/internal/repo/reports"
	screeningrpc "portal/bff/internal/repo/screening"
	"portal/bff/pkg/credentials"
)

func Run(args []string) error {
	return run(args, production)
}

func production(config.Settings) (dependencies, error) {
	auth, err := iam.Dial("iam:50051", "/run/iam-tls")
	if err != nil {
		return dependencies{}, err
	}
	dsn := os.Getenv("BFF_DATABASE_URL")
	if dsn == "" {
		dsn, err = config.DatabaseDSN("/run/secrets/db-password")
		if err != nil {
			return dependencies{}, err
		}
	}
	db, err := archive.Open(dsn)
	if err != nil {
		return dependencies{}, err
	}
	address := os.Getenv("CONTENT_GRPC_ADDRESS")
	if address == "" {
		address = "content:50051"
	}
	reads, err := contentrpc.Dial(address, "/run/iam-tls")
	if err != nil {
		db.Close()
		return dependencies{}, err
	}
	brokers := os.Getenv("SCREENING_KAFKA_BROKERS")
	if brokers == "" {
		brokers = "kafka:19092"
	}
	screeningOwner, err := screeningrpc.Open(db, brokers)
	if err != nil {
		reads.Close()
		db.Close()
		return dependencies{}, err
	}
	key, err := credentials.ReadCommandKey("/run/cabinet-auth/key")
	if err != nil {
		screeningOwner.Close()
		reads.Close()
		db.Close()
		return dependencies{}, err
	}
	cabinet, err := cabinetremote.Dial("cabinet:50051", "/run/iam-tls", "kafka:19092", key)
	if err != nil {
		screeningOwner.Close()
		reads.Close()
		db.Close()
		return dependencies{}, err
	}
	brokers = os.Getenv("REPORT_BROKERS")
	if brokers == "" {
		brokers = "kafka:19092"
	}
	docs, err := reports.Dial("documents:50051", "/run/iam-tls", brokers, "/run/report-auth/key", db)
	if err != nil {
		cabinet.Close()
		screeningOwner.Close()
		reads.Close()
		db.Close()
		return dependencies{}, err
	}
	aiConn, err := credentials.DialPrivate("ai:50051", "/run/iam-tls")
	if err != nil {
		docs.Close()
		cabinet.Close()
		screeningOwner.Close()
		reads.Close()
		db.Close()
		return dependencies{}, err
	}
	return dependencies{auth: auth, archive: db, contentReads: reads, screeningOwner: screeningOwner, cabinet: cabinet, reportDocs: docs, aiConn: aiConn}, nil
}

func run(args []string, open func(config.Settings) (dependencies, error)) error {
	flags := flag.NewFlagSet("bff", flag.ContinueOnError)
	addr := flags.String("addr", "", "listen address (defaults to BFF_HTTP_ADDR)")
	cert := flags.String("tls-cert", "", "PEM certificate for direct HTTPS (otherwise terminate TLS at ingress)")
	key := flags.String("tls-key", "", "PEM private key for direct HTTPS")
	if err := flags.Parse(args); err != nil {
		return err
	}
	if (*cert == "") != (*key == "") {
		return errors.New("supply both -tls-cert and -tls-key")
	}
	root, err := config.Root()
	if err != nil {
		return err
	}
	cfg, err := config.Load(root)
	if err != nil {
		return err
	}
	if *addr == "" {
		*addr = cfg.HTTP.Address
	}
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer cancel()
	deps, err := open(cfg)
	if err != nil {
		return err
	}
	if deps.aiConn != nil {
		defer deps.aiConn.Close()
	}
	if deps.archive != nil {
		defer deps.archive.Close()
	}
	if deps.reportDocs != nil {
		defer deps.reportDocs.Close()
	}
	if deps.cabinet != nil {
		defer deps.cabinet.Close()
	}
	if deps.screeningOwner != nil {
		defer deps.screeningOwner.Close()
	}
	if deps.contentReads != nil {
		defer deps.contentReads.Close()
	}
	if cfg.Delivery.Enabled {
		var stop func()
		deps.delivery, stop, err = startDelivery(ctx, cfg.Delivery)
		if err != nil {
			return err
		}
		defer stop()
	}
	if cfg.ContentCommands.Enabled {
		var stop func()
		deps.contentCommands, stop, err = startContentCommands(cfg.ContentCommands, deps.archive)
		if err != nil {
			return err
		}
		defer stop()
	}
	handler, err := build(root, cfg, deps)
	if err != nil {
		return err
	}
	server := &http.Server{
		Handler:           handler,
		ReadHeaderTimeout: cfg.HTTP.ReadHeaderTimeout,
		ReadTimeout:       cfg.HTTP.ReadTimeout,
		WriteTimeout:      cfg.HTTP.WriteTimeout,
		IdleTimeout:       cfg.HTTP.IdleTimeout,
	}
	ln, err := net.Listen("tcp", *addr)
	if err != nil {
		return err
	}
	done := make(chan error, 1)
	go func() {
		if *cert != "" {
			done <- server.ServeTLS(ln, *cert, *key)
		} else {
			done <- server.Serve(ln)
		}
	}()
	slog.Info("BFF listening", "address", ln.Addr(), "service", cfg.Name)
	select {
	case err = <-done:
		return err
	case <-ctx.Done():
		shutdown, stop := context.WithTimeout(context.Background(), cfg.HTTP.ShutdownTimeout)
		defer stop()
		return server.Shutdown(shutdown)
	}
}
