package screening

import (
	"context"

	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"

	"portal/documents/internal/documents"
	common "portal/documents/internal/gen/commonv1"
	model "portal/documents/internal/gen/screeningmodel"
	pb "portal/documents/internal/gen/screeningv1"
)

type Client struct {
	rpc pb.ScreeningQueryServiceClient
}

func New(conn grpc.ClientConnInterface) Client {
	return Client{rpc: pb.NewScreeningQueryServiceClient(conn)}
}

func (c Client) Available(ctx context.Context, actor documents.Actor, resultID string, version uint64) (bool, error) {
	ctx = metadata.AppendToOutgoingContext(ctx, "cookie", "portal_session="+actor.Token)
	reply, err := c.rpc.GetResult(ctx, &pb.GetResultRequest{
		Context: &common.RequestContext{Actor: &common.ActorContext{SubjectId: actor.SubjectID, SessionId: actor.SessionID}},
		Result:  &model.ResultReference{ResultId: resultID, Version: version},
	})
	switch status.Code(err) {
	case codes.NotFound, codes.PermissionDenied, codes.Unauthenticated, codes.FailedPrecondition:
		return false, nil
	case codes.OK:
		return reply.GetReference().GetResultId() == resultID && reply.GetReference().GetVersion() == version &&
			reply.GetSubjectId() == actor.SubjectID, nil
	default:
		return false, err
	}
}
