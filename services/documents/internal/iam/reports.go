package iam

import (
	"context"
	"google.golang.org/protobuf/types/known/timestamppb"
	common "portal/documents/internal/gen/commonv1"
	pb "portal/documents/internal/gen/iamv1"
	wire "portal/reportwire"
	"time"
)

func (c Client) ReportCommand(ctx context.Context, cmd wire.Command) (time.Time, int64, error) {
	kind, target := "doctor_report", cmd.Report
	if !cmd.Doctor {
		kind, target = "result", cmd.Result
	}
	resource := &common.ResourceReference{ResourceType: kind, ResourceId: target}
	if cmd.Version > 0 {
		resource.Version = &cmd.Version
	}
	decision, err := c.rpc.CheckReportCommandAccess(ctx, &pb.CheckContentCommandAccessRequest{Context: &common.RequestContext{Actor: &common.ActorContext{SubjectId: cmd.Subject, SessionId: cmd.Session}}, Action: cmd.Action, Resource: resource, CommandId: cmd.ID, OperationId: cmd.Operation, IssuedAt: timestamppb.New(cmd.At)})
	lease, err := validDecision(decision, err)
	return lease, decision.GetConsentGeneration(), err
}
func (c Client) ShareOwner(ctx context.Context, owner, report, share string, generation int64) (time.Time, error) {
	return validDecision(c.rpc.CheckShareOwner(ctx, &pb.ShareOwnerRequest{OwnerId: owner, ReportId: report, ShareId: share, ConsentGeneration: generation}))
}
