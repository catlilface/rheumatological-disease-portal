package screening

import (
	"context"
	"google.golang.org/grpc/metadata"
	"portal/documents/internal/documents"
	common "portal/documents/internal/gen/commonv1"
	pb "portal/documents/internal/gen/reportv1"
)

// Exact availability from the archive that supplied the immutable report input.
type Archive struct{ RPC pb.ReportSourcesClient }

func (c Archive) Available(ctx context.Context, a documents.Actor, id string, v uint64) (bool, error) {
	ctx = metadata.AppendToOutgoingContext(ctx, "authorization", "Bearer "+a.Token)
	r, e := c.RPC.CheckExact(ctx, &pb.ExactSource{Actor: &common.ActorContext{SubjectId: a.SubjectID, SessionId: a.SessionID}, Id: id, Version: v})
	return r.GetAvailable(), e
}
