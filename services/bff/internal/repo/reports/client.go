package reports

import (
	"context"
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
	"io"
	"os"
	"path/filepath"
	common "portal/bff/internal/gen/commonv1"
	files "portal/bff/internal/gen/filesv1"
	pb "portal/bff/internal/gen/reportv1"
	"portal/bff/internal/models"
	"portal/bff/internal/repo/content"
	"portal/bff/internal/service"
	wire "portal/reportwire"
	"strings"
	"time"
)

type Client struct {
	conn  *grpc.ClientConn
	rpc   pb.ReportDocumentsClient
	files files.FilesQueryServiceClient
	k     *kgo.Client
	key   wire.Key
	j     content.IntentJournal
}

func Dial(addr, dir, brokers, keyfile string, j content.IntentJournal) (*Client, error) {
	key, e := wire.ReadKey(keyfile)
	if e != nil {
		return nil, e
	}
	cert, e := tls.LoadX509KeyPair(filepath.Join(dir, "tls.crt"), filepath.Join(dir, "tls.key"))
	if e != nil {
		return nil, e
	}
	ca, e := os.ReadFile(filepath.Join(dir, "ca.crt"))
	if e != nil {
		return nil, e
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(ca) {
		return nil, errors.New("invalid Documents CA")
	}
	conn, e := grpc.NewClient(addr, grpc.WithTransportCredentials(credentials.NewTLS(&tls.Config{ServerName: "documents", MinVersion: tls.VersionTLS12, Certificates: []tls.Certificate{cert}, RootCAs: roots})), grpc.WithDisableRetry())
	if e != nil {
		return nil, e
	}
	k, e := kgo.NewClient(kgo.SeedBrokers(strings.Split(brokers, ",")...), kgo.AllowAutoTopicCreation())
	if e != nil {
		conn.Close()
		return nil, e
	}
	return &Client{conn, pb.NewReportDocumentsClient(conn), files.NewFilesQueryServiceClient(conn), k, key, j}, nil
}
func (c *Client) Close() { c.k.Close(); c.conn.Close() }
func unavailable() error { return models.Fail(models.Unavailable, "REPORTS_UNAVAILABLE") }
func failure(e error) error {
	switch status.Code(e) {
	case codes.NotFound:
		return models.NotFound()
	case codes.FailedPrecondition:
		return models.Fail(models.Gone, "SHARE_EXPIRED_OR_REVOKED")
	case codes.Unauthenticated:
		return models.Fail(models.Unauthenticated, "SESSION_REQUIRED")
	case codes.PermissionDenied:
		return models.Fail(models.Forbidden, "ACCESS_DENIED")
	}
	return unavailable()
}
func request(ctx context.Context, l *service.Login, id string) (context.Context, *pb.ReadReport) {
	return metadata.AppendToOutgoingContext(ctx, "authorization", "Bearer "+l.Access), &pb.ReadReport{Id: id, Context: &common.RequestContext{Actor: &common.ActorContext{SubjectId: l.Actor.ID, SessionId: l.SessionID}, RequestId: uuid.NewString()}}
}
func (c *Client) Report(ctx context.Context, l *service.Login, id string) (models.Report, error) {
	ctx, r := request(ctx, l, id)
	v, e := c.rpc.GetReport(ctx, r)
	if e != nil {
		return models.Report{}, failure(e)
	}
	out := models.Report{ID: id, Status: "ready", Snapshot: v.SnapshotAt.AsTime()}
	if v.Id != id || v.SnapshotAt.CheckValid() != nil || json.Unmarshal(v.SpecificationJson, &out.Specification) != nil {
		return out, unavailable()
	}
	return out, nil
}
func (c *Client) PDF(ctx context.Context, l *service.Login, id string) ([]byte, error) {
	ctx, r := request(ctx, l, id)
	st, e := c.files.DownloadFile(ctx, &files.DownloadFileRequest{Context: r.Context, FileId: id})
	if e != nil {
		return nil, failure(e)
	}
	first, e := st.Recv()
	if e != nil {
		return nil, failure(e)
	}
	m := first.GetMetadata()
	if m == nil || m.ReportId != id || m.FileId != id || m.MediaType != "application/pdf" || m.SizeBytes > wire.MaxPDF || m.SizeBytes == 0 {
		return nil, unavailable()
	}
	b := make([]byte, 0, m.SizeBytes)
	for {
		f, e := st.Recv()
		if errors.Is(e, io.EOF) {
			break
		}
		if e != nil {
			return nil, failure(e)
		}
		p := f.GetData()
		if len(p) == 0 || len(p) > 65536 || len(b)+len(p) > cap(b) {
			return nil, unavailable()
		}
		b = append(b, p...)
	}
	if len(b) != int(m.SizeBytes) || !m.AccessExpiresAt.AsTime().After(time.Now()) {
		return nil, unavailable()
	}
	return b, nil
}
func (c *Client) Share(ctx context.Context, l *service.Login, id, share string) (models.Share, error) {
	ctx, r := request(ctx, l, id)
	r.ShareId = share
	v, e := c.rpc.GetShare(ctx, r)
	if e != nil {
		return models.Share{}, failure(e)
	}
	if v.Id != share || v.ReportId != id || v.FragmentToken == "" {
		return models.Share{}, unavailable()
	}
	return models.Share{ID: share, Report: id, Issued: v.IssuedAt.AsTime(), Expires: v.ExpiresAt.AsTime(), URL: v.IssueOrigin + "/shared-report#" + v.FragmentToken}, nil
}
func (c *Client) Redeem(ctx context.Context, token string) (models.Report, error) {
	v, e := c.rpc.Redeem(ctx, &pb.RedeemRequest{Token: token})
	if e != nil {
		return models.Report{}, failure(e)
	}
	if _, e = uuid.Parse(v.ReportId); e != nil || len(v.Pdf) > wire.MaxPDF || len(v.Pdf) == 0 {
		return models.Report{}, unavailable()
	}
	return models.Report{ID: v.ReportId, PDF: v.Pdf}, nil
}
func (c *Client) Operation(ctx context.Context, l *service.Login, owner, id string) (models.Operation, error) {
	ctx, r := request(ctx, l, id)
	r.OperationOwner = owner
	v, e := c.rpc.GetOperation(ctx, r)
	// The broker ACK can precede the first committed operation. A short wait
	// preserves immediate receipt reads without inventing a pending outcome.
	for _, delay := range []time.Duration{25 * time.Millisecond, 75 * time.Millisecond, 200 * time.Millisecond, 500 * time.Millisecond} {
		if status.Code(e) != codes.NotFound {
			break
		}
		select {
		case <-ctx.Done():
			return models.Operation{}, unavailable()
		case <-time.After(delay):
		}
		v, e = c.rpc.GetOperation(ctx, r)
	}
	if e != nil {
		return models.Operation{}, failure(e)
	}
	out := models.Operation{ID: id, State: "succeeded", UpdatedAt: v.UpdatedAt.AsTime(), Resources: []models.Resource{}}
	if v.OperationId != id || v.UpdatedAt.CheckValid() != nil {
		return out, unavailable()
	}
	switch v.State {
	case common.OperationState_OPERATION_STATE_REJECTED:
		out.State = "rejected"
		out.Error = &models.Problem{Code: v.GetError().GetCode(), Message: "Report command denied"}
	case common.OperationState_OPERATION_STATE_SUCCEEDED:
		for _, r := range v.Resources {
			out.Resources = append(out.Resources, models.Ref(r.ResourceType, r.ResourceId))
		}
	default:
		return out, unavailable()
	}
	return out, nil
}

// SendSnapshot accepts only the caller's already authorized, selected text.
// Derive all public metadata and the exact source reference from the same request.
func (c *Client) SendSnapshot(ctx context.Context, l *service.Login, key string, fp [32]byte, at time.Time, spec models.ReportRequest, lines []string) (service.OperationKey, error) {
	metadata, e := json.Marshal(spec)
	if e != nil {
		return service.OperationKey{}, e
	}
	cmd := wire.Command{At: at, Action: wire.Create, Doctor: spec.Kind == models.DoctorReport, Spec: metadata, Lines: lines}
	if spec.Result != nil {
		cmd.Result = spec.Result.ID
		cmd.Version = uint64(spec.Result.Version)
	}
	return c.Send(ctx, l, key, fp, cmd)
}

func (c *Client) Send(ctx context.Context, l *service.Login, key string, fp [32]byte, cmd wire.Command) (service.OperationKey, error) {
	owner := "files"
	if cmd.Action == wire.Create {
		owner = "reporting"
	}
	intent, e := c.j.PrepareContentIntent(l.Actor.ID, key, fp, func() (models.ContentIntent, error) {
		newID := func() string { return uuid.Must(uuid.NewV7()).String() }
		cmd.ID, cmd.Operation, cmd.Session, cmd.Subject = newID(), newID(), l.SessionID, l.Actor.ID
		if cmd.At.IsZero() {
			cmd.At = time.Now().UTC()
		}
		if cmd.Action == wire.Create {
			cmd.Report = newID()
		}
		if cmd.Action == wire.Issue {
			cmd.Share = newID()
		}
		data, e := c.key.Seal(cmd)
		if e != nil {
			return models.ContentIntent{}, models.Fail(models.Invalid, "REPORT_TOO_LARGE")
		}
		return models.ContentIntent{CommandID: cmd.ID, OperationID: cmd.Operation, Key: cmd.ID, Topic: wire.Topic, Payload: data}, nil
	})
	if e != nil {
		return service.OperationKey{}, e
	}
	if !intent.Acknowledged {
		// Never replay an inline-PDF preview intent onto the snapshot transport.
		if intent.Topic != wire.Topic {
			return service.OperationKey{}, unavailable()
		}
		e = c.k.ProduceSync(ctx, &kgo.Record{Topic: wire.Topic, Key: []byte(intent.CommandID), Value: intent.Payload}).FirstErr()
		if e != nil {
			return service.OperationKey{}, unavailable()
		}
		if e = c.j.AcknowledgeContentIntent(l.Actor.ID, key, fp); e != nil {
			return service.OperationKey{}, unavailable()
		}
	}
	return service.OperationKey{Actor: l.Actor.ID, Owner: owner, ID: intent.OperationID}, nil
}
