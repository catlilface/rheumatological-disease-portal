package rpc

import (
	"bytes"
	"context"
	"crypto/sha256"
	"database/sql"
	"errors"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/types/known/timestamppb"
	"io"
	"portal/documents/internal/documents"
	common "portal/documents/internal/gen/commonv1"
	pb "portal/documents/internal/gen/reportv1"
	wire "portal/reportwire"
	"time"
)

type ShareAuthority interface {
	ShareOwner(context.Context, string, string, string, int64) (time.Time, error)
}
type Reports struct {
	pb.UnimplementedReportDocumentsServer
	Service documents.Service
	DB      *sql.DB
	Owner   ShareAuthority
	Key     wire.Key
}

func readError(e error) error {
	if errors.Is(e, sql.ErrNoRows) {
		return rpcError(documents.ErrDenied)
	}
	return rpcError(e)
}
func (s Reports) GetReport(ctx context.Context, r *pb.ReadReport) (*pb.ReportInfo, error) {
	a, e := actorFrom(ctx, r.Context)
	if e != nil {
		return nil, e
	}
	d, e := s.Service.Metadata(ctx, a, r.Id)
	if e != nil {
		return nil, rpcError(e)
	}
	out := &pb.ReportInfo{Id: d.ReportID, SnapshotAt: timestamppb.New(d.CreatedAt)}
	e = s.DB.QueryRowContext(ctx, "SELECT specification FROM report_exports WHERE file_id=$1", d.ID).Scan(&out.SpecificationJson)
	return out, readError(e)
}
func (s Reports) GetOperation(ctx context.Context, r *pb.ReadReport) (*common.Operation, error) {
	a, e := actorFrom(ctx, r.Context)
	if e != nil {
		return nil, e
	}
	var d documents.Document
	var failure sql.NullString
	var act, id string
	var at time.Time
	d.ID = r.Id
	if r.OperationOwner != "reporting" && r.OperationOwner != "files" {
		return nil, rpcError(documents.ErrDenied)
	}
	e = s.DB.QueryRowContext(ctx, `SELECT owner_id,doctor,action,resource_id,failure_code,created_at FROM report_operations WHERE id=$1 AND owner_id=$2 AND (action='requestPdf')=$3`, r.Id, a.SubjectID, r.OperationOwner == "reporting").Scan(&d.OwnerID, &d.Doctor, &act, &id, &failure, &at)
	if e != nil {
		return nil, readError(e)
	}
	if _, e = s.Service.Authority.Check(ctx, a, d, "getOperation"); e != nil {
		return nil, rpcError(e)
	}
	op := &common.Operation{OperationId: r.Id, CreatedAt: timestamppb.New(at), UpdatedAt: timestamppb.New(at), State: common.OperationState_OPERATION_STATE_SUCCEEDED}
	if failure.Valid {
		op.State = common.OperationState_OPERATION_STATE_REJECTED
		op.Error = &common.OperationError{Code: failure.String, Message: "Report command denied"}
	} else {
		kind := "report"
		if act != wire.Create {
			kind = "share"
		}
		op.Resources = []*common.ResourceReference{{ResourceType: kind, ResourceId: id}}
	}
	return op, nil
}
func gone() error { return status.Error(codes.FailedPrecondition, "grant unavailable") }
func (s Reports) GetShare(ctx context.Context, r *pb.ReadReport) (*pb.ShareInfo, error) {
	a, e := actorFrom(ctx, r.Context)
	if e != nil {
		return nil, e
	}
	doc, e := s.Service.Metadata(ctx, a, r.Id)
	if e != nil {
		return nil, rpcError(e)
	}
	if !doc.Doctor {
		return nil, rpcError(documents.ErrDenied)
	}
	var issued, expires time.Time
	var origin string
	var revoked bool
	var generation sql.NullInt64
	e = s.DB.QueryRowContext(ctx, `SELECT origin,issued_at,expires_at,revoked_at IS NOT NULL,consent_generation FROM report_doctor_shares WHERE file_id=$1 AND id=$2`, doc.ID, r.ShareId).Scan(&origin, &issued, &expires, &revoked, &generation)
	if e != nil {
		return nil, readError(e)
	}
	if !generation.Valid || revoked || !time.Now().Before(expires) {
		return nil, gone()
	}
	if _, e = s.Owner.ShareOwner(ctx, doc.OwnerID, r.Id, r.ShareId, generation.Int64); errors.Is(e, documents.ErrDenied) {
		return nil, gone()
	} else if e != nil {
		return nil, rpcError(e)
	}
	return &pb.ShareInfo{Id: r.ShareId, ReportId: r.Id, IssuedAt: timestamppb.New(issued), ExpiresAt: timestamppb.New(expires), FragmentToken: s.Key.GrantToken(r.ShareId), IssueOrigin: origin}, nil
}
func (s Reports) Redeem(ctx context.Context, r *pb.RedeemRequest) (*pb.SharedPDF, error) {
	if e := requireBFF(ctx); e != nil {
		return nil, e
	}
	id, ok := s.Key.VerifyGrant(r.Token)
	if !ok {
		return nil, rpcError(documents.ErrDenied)
	}
	ctx, cancel := context.WithTimeout(ctx, 4*time.Second)
	defer cancel()
	tx, e := s.DB.BeginTx(ctx, nil)
	if e != nil {
		return nil, rpcError(e)
	}
	defer tx.Rollback()
	var owner, report, object string
	var size int64
	var digest []byte
	var expires time.Time
	var revoked bool
	var generation sql.NullInt64
	e = tx.QueryRowContext(ctx, `SELECT f.owner_id,f.id,f.object_key,f.size_bytes,f.sha256,least(s.expires_at,g.expires_at),s.revoked_at IS NOT NULL OR g.revoked_at IS NOT NULL,consent_generation FROM report_doctor_shares s JOIN stored_files f ON s.file_id=f.id JOIN LATERAL(SELECT expires_at,revoked_at FROM download_grants WHERE file_id=f.id AND subject_id=f.owner_id AND issued_at<=now() ORDER BY issued_at DESC,id DESC LIMIT 1 FOR SHARE)g ON true WHERE s.id=$1 AND f.doctor FOR SHARE OF s`, id).Scan(&owner, &report, &object, &size, &digest, &expires, &revoked, &generation)
	if e != nil {
		return nil, readError(e)
	}
	if !generation.Valid || revoked || !time.Now().Before(expires) {
		return nil, gone()
	}
	lease, e := s.Owner.ShareOwner(ctx, owner, report, id, generation.Int64)
	if errors.Is(e, documents.ErrDenied) {
		return nil, gone()
	}
	if e != nil {
		return nil, rpcError(e)
	}
	out := &pb.SharedPDF{ReportId: report}
	if size <= 0 || size > wire.MaxPDF || object != "report/"+report {
		return nil, rpcError(documents.ErrUnavailable)
	}
	body, e := s.Service.Objects.Open(ctx, object)
	if e != nil {
		return nil, rpcError(e)
	}
	defer body.Close()
	out.Pdf, e = io.ReadAll(io.LimitReader(body, size+1))
	hash := sha256.Sum256(out.Pdf)
	if e != nil || int64(len(out.Pdf)) != size || !bytes.Equal(hash[:], digest) {
		return nil, rpcError(documents.ErrChecksum)
	}
	if !time.Now().Before(expires) {
		return nil, gone()
	}
	if !time.Now().Before(lease) {
		return nil, rpcError(documents.ErrUnavailable)
	}
	if e = tx.Commit(); e != nil {
		return nil, rpcError(e)
	}
	return out, nil
}
