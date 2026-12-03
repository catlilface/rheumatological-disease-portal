package cabinet

import (
	"context"
	"crypto/tls"
	"errors"
	"github.com/jackc/pgx/v5/pgxpool"
	"github.com/twmb/franz-go/pkg/kgo"
	"google.golang.org/grpc"
	grpccredentials "google.golang.org/grpc/credentials"
	"net"
	"net/url"
	"os"
	pb "portal/bff/internal/gen/cabinetv1"
	"portal/bff/internal/repo/iam"
	"portal/bff/pkg/credentials"
	"strings"
)

func Serve(ctx context.Context) error {
	cfg, e := tlsConfig("/run/iam-tls")
	if e != nil {
		return e
	}
	cfg.ClientAuth = tls.RequireAndVerifyClientCert
	auth, e := iam.Dial("iam:50051", "/run/iam-tls")
	if e != nil {
		return e
	}
	password, e := os.ReadFile("/run/secrets/db-password")
	if e != nil {
		return errors.New("cabinet database password unavailable")
	}
	dsn := url.URL{Scheme: "postgres", Host: "postgres:5432", Path: "mis_cabinet", User: url.UserPassword("mis_cabinet_app", strings.TrimSpace(string(password))), RawQuery: "sslmode=disable"}
	db, e := pgxpool.New(ctx, dsn.String())
	if e != nil {
		return errors.New("cabinet database unavailable")
	}
	defer db.Close()
	if _, e = db.Exec(ctx, "SELECT id FROM cabinet_operations LIMIT 0"); e != nil {
		return errors.New("cabinet schema unavailable")
	}
	key, e := credentials.ReadCommandKey("/run/cabinet-auth/key")
	if e != nil {
		return e
	}
	a, e := envelope(key)
	if e != nil {
		return e
	}
	k, e := kgo.NewClient(kgo.SeedBrokers("kafka:19092"), kgo.ConsumeTopics(Topic), kgo.ConsumerGroup("cabinet-owner-v1"), kgo.AllowAutoTopicCreation(), kgo.DisableAutoCommit())
	if e != nil {
		return e
	}
	defer k.Close()
	ln, e := net.Listen("tcp", ":50051")
	if e != nil {
		return e
	}
	srv := grpc.NewServer(grpc.Creds(grpccredentials.NewTLS(cfg)))
	defer srv.Stop()
	owner := &Owner{DB: db, IAM: auth}
	pb.RegisterCabinetQueriesServer(srv, owner)
	ctx, stop := context.WithCancel(ctx)
	defer stop()
	done := make(chan error, 2)
	go func() { done <- owner.Consume(ctx, k, a) }()
	go func() { done <- srv.Serve(ln) }()
	select {
	case <-ctx.Done():
		return nil
	case e := <-done:
		return e
	}
}
