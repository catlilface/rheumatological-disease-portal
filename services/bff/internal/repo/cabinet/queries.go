package cabinet

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"github.com/google/uuid"
	"github.com/jackc/pgx/v5"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/peer"
	"google.golang.org/grpc/status"
	pb "portal/bff/internal/gen/cabinetv1"
	"portal/bff/internal/models"
	"strings"
	"time"
)

func rpcError(err error) error {
	var p *models.Problem
	if errors.As(err, &p) {
		switch p.Kind {
		case models.Missing:
			return status.Error(codes.NotFound, "not found")
		case models.Invalid:
			return status.Error(codes.InvalidArgument, "invalid query")
		case models.Forbidden:
			return status.Error(codes.PermissionDenied, "denied")
		case models.Unauthenticated:
			return status.Error(codes.Unauthenticated, "session required")
		}
	}
	return status.Error(codes.Unavailable, "cabinet unavailable")
}
func (o *Owner) Read(ctx context.Context, q *pb.CabinetQuery) (*pb.CabinetView, error) {
	caller, ok := peer.FromContext(ctx)
	if !ok {
		return nil, status.Error(codes.PermissionDenied, "denied")
	}
	tls, ok := caller.AuthInfo.(credentials.TLSInfo)
	if !ok || len(tls.State.VerifiedChains) == 0 {
		return nil, status.Error(codes.PermissionDenied, "denied")
	}
	cn := tls.State.VerifiedChains[0][0].Subject.CommonName
	if cn != "bff" && !(cn == "reporting" && q.Action == "doctorSnapshot") {
		return nil, status.Error(codes.PermissionDenied, "denied")
	}
	headers := metadata.ValueFromIncomingContext(ctx, "authorization")
	if len(headers) != 1 || !strings.HasPrefix(headers[0], "Bearer ") {
		return nil, status.Error(codes.Unauthenticated, "session required")
	}
	ctx, cancel := context.WithTimeout(ctx, 4*time.Second)
	defer cancel()
	l, e := o.IAM.Session(ctx, strings.TrimPrefix(headers[0], "Bearer "))
	if e != nil {
		return nil, rpcError(e)
	}
	if l.SessionID != q.SessionId {
		return nil, status.Error(codes.Unauthenticated, "session changed")
	}
	subject := l.Actor.ID
	owner := subject
	action := q.Action
	var additionalReads []string
	ref := models.Ref("cabinet", subject)
	switch action {
	case "lookupReceipt":
		action = "getOnboarding"
		if _, e := uuid.Parse(q.Target); e != nil || len(q.Fingerprint) != 32 {
			return nil, status.Error(codes.InvalidArgument, "invalid intent")
		}
	case "getOperation":
		if _, e := uuid.Parse(q.Target); e != nil {
			return nil, status.Error(codes.InvalidArgument, "invalid operation")
		}
		ref = models.Ref("cabinet_operation", q.Target)
		// A caller-supplied UUID never establishes ownership for the audit.
		owner = ""
		if l.Actor.RequirePatient() == nil {
			var exists bool
			if err := o.DB.QueryRow(ctx, "SELECT EXISTS(SELECT FROM cabinet_operations WHERE subject=$1 AND id=$2)", subject, q.Target).Scan(&exists); err != nil {
				return nil, rpcError(err)
			}
			if exists {
				owner = subject
			}
		}
	case "aiClinicalFacts":
		// The projection combines these existing, independently audited reads.
		action = "getOnboarding"
		additionalReads = []string{"listMedications", "listDoses", "listDiaryEntries"}
	case "doctorSnapshot":
		action = "requestPdf"
		if q.FromDate == "" || q.ToDate == "" {
			return nil, status.Error(codes.InvalidArgument, "period required")
		}
	case "getOnboarding", "getReminderSettings", "listMedications", "listDoses", "listNotifications", "listDiaryEntries", "getDiaryEntry":
	default:
		return nil, status.Error(codes.InvalidArgument, "unknown query")
	}
	if q.Limit < 0 || q.Limit > 100 || q.Offset < 0 {
		return nil, status.Error(codes.InvalidArgument, "invalid window")
	}
	until, e := o.IAM.Check(ctx, l, action, ref, owner)
	if e != nil {
		return nil, rpcError(e)
	}
	if e = l.Actor.RequirePatient(); e != nil {
		return nil, rpcError(e)
	}
	for _, read := range additionalReads {
		deadline, err := o.IAM.Check(ctx, l, read, ref, owner)
		if err != nil {
			return nil, rpcError(err)
		}
		if deadline.Before(until) {
			until = deadline
		}
	}
	if !time.Now().Before(until) {
		return nil, rpcError(unavailable())
	}
	var raw []byte
	switch q.Action {
	case "lookupReceipt":
		var fp []byte
		var id string
		e = o.DB.QueryRow(ctx, "SELECT fingerprint,id::text FROM cabinet_operations WHERE subject=$1 AND intent=$2", subject, q.Target).Scan(&fp, &id)
		if e == nil && !bytes.Equal(fp, q.Fingerprint) {
			return nil, status.Error(codes.AlreadyExists, "key reused")
		}
		raw, _ = json.Marshal(id)
	case "getOperation":
		e = o.DB.QueryRow(ctx, "SELECT outcome FROM cabinet_operations WHERE subject=$1 AND id=$2", subject, q.Target).Scan(&raw)
	default:
		var c *models.Cabinet
		c, e = load(ctx, o.DB, subject)
		if e == nil {
			var v any
			v, e = projection(c, q, time.Now())
			if e == nil {
				raw, e = json.Marshal(v)
			}
		}
	}
	if errors.Is(e, pgx.ErrNoRows) {
		return nil, rpcError(models.NotFound())
	}
	if e != nil {
		return nil, rpcError(e)
	}
	if !time.Now().Before(until) {
		return nil, rpcError(unavailable())
	}
	return &pb.CabinetView{Json: raw}, nil
}
func projection(c *models.Cabinet, q *pb.CabinetQuery, now time.Time) (any, error) {
	w := models.Window{Limit: int(q.Limit), Offset: int(q.Offset)}
	if w.Limit == 0 {
		w.Limit = 20
	}
	p := models.Period{From: q.FromDate, To: q.ToDate}
	switch q.Action {
	case "aiClinicalFacts":
		return c.AIClinicalFacts(), nil
	case "getOnboarding":
		return c.Onboarding(), nil
	case "getReminderSettings":
		return c.Reminders(), nil
	case "listMedications":
		return c.Medications(w), nil
	case "listDoses":
		return c.Doses(p, q.Status, q.MedicationId, w, now)
	case "listNotifications":
		return c.NoticesAt(q.Unread, w, now), nil
	case "listDiaryEntries":
		return c.Entries(p, w)
	case "getDiaryEntry":
		return c.Entry(q.Target)
	case "doctorSnapshot":
		return c.DoctorSnapshot(p, q.Sections, now)
	}
	return nil, models.NotFound()
}
