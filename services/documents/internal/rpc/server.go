package rpc

import (
	"context"
	"errors"
	"io"
	"strings"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/peer"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/types/known/timestamppb"

	"portal/documents/internal/documents"
	common "portal/documents/internal/gen/commonv1"
	pb "portal/documents/internal/gen/filesv1"
	model "portal/documents/internal/gen/screeningmodel"
)

type Server struct {
	pb.UnimplementedFilesQueryServiceServer
	Service documents.Service
}

func requireBFF(ctx context.Context) error {
	info, ok := peer.FromContext(ctx)
	if !ok {
		return status.Error(codes.Unauthenticated, "client identity required")
	}
	tlsInfo, ok := info.AuthInfo.(credentials.TLSInfo)
	if !ok || len(tlsInfo.State.VerifiedChains) == 0 || len(tlsInfo.State.PeerCertificates) == 0 ||
		tlsInfo.State.PeerCertificates[0].Subject.CommonName != "bff" {
		return status.Error(codes.PermissionDenied, "client identity denied")
	}
	return nil
}
func actorFrom(ctx context.Context, request *common.RequestContext) (documents.Actor, error) {
	if err := requireBFF(ctx); err != nil {
		return documents.Actor{}, err
	}
	tokens := metadata.ValueFromIncomingContext(ctx, "authorization")
	actor := request.GetActor()
	if len(tokens) != 1 || !strings.HasPrefix(tokens[0], "Bearer ") || actor.GetSubjectId() == "" || actor.GetSessionId() == "" {
		return documents.Actor{}, status.Error(codes.Unauthenticated, "session required")
	}
	token := strings.TrimPrefix(tokens[0], "Bearer ")
	if token == "" || strings.ContainsAny(token, "; \t\r\n") {
		return documents.Actor{}, status.Error(codes.Unauthenticated, "session required")
	}
	return documents.Actor{SubjectID: actor.GetSubjectId(), SessionID: actor.GetSessionId(), Token: token}, nil
}

func rpcError(err error) error {
	if err == nil {
		return nil
	}
	if errors.Is(err, documents.ErrDenied) {
		return status.Error(codes.NotFound, "document unavailable")
	}
	if errors.Is(err, documents.ErrObjectSize) || errors.Is(err, io.ErrUnexpectedEOF) {
		return status.Error(codes.DataLoss, "document size mismatch")
	}
	if errors.Is(err, documents.ErrChecksum) {
		return status.Error(codes.DataLoss, "document checksum mismatch")
	}
	if errors.Is(err, context.Canceled) {
		return status.Error(codes.Canceled, "request canceled")
	}
	return status.Error(codes.Unavailable, "document service unavailable")
}

func fileMetadata(doc documents.Document) *pb.FileMetadata {
	return &pb.FileMetadata{
		FileId: doc.ID, ReportId: doc.ReportID, Filename: doc.Filename, MediaType: doc.MediaType,
		SourceResult: &model.ResultReference{ResultId: doc.ResultID, Version: doc.ResultVersion},
		SizeBytes:    uint64(doc.Size), CreatedAt: timestamppb.New(doc.CreatedAt), AccessExpiresAt: timestamppb.New(doc.AccessExpiresAt),
	}
}

func (s Server) GetFile(ctx context.Context, request *pb.GetFileRequest) (*pb.FileMetadata, error) {
	actor, err := actorFrom(ctx, request.GetContext())
	if err != nil {
		return nil, err
	}
	doc, err := s.Service.Metadata(ctx, actor, request.GetFileId())
	if err != nil {
		return nil, rpcError(err)
	}
	return fileMetadata(doc), nil
}

func (s Server) DownloadFile(request *pb.DownloadFileRequest, stream pb.FilesQueryService_DownloadFileServer) error {
	actor, err := actorFrom(stream.Context(), request.GetContext())
	if err != nil {
		return err
	}
	send := func(ctx context.Context, frame *pb.DownloadFileResponse) error {
		if err := ctx.Err(); err != nil {
			return err
		}
		result := make(chan error, 1)
		go func() { result <- stream.Send(frame) }()
		select {
		case err := <-result:
			return err
		case <-ctx.Done():
			return ctx.Err()
		}
	}
	return rpcError(s.Service.Download(stream.Context(), actor, request.GetFileId(),
		func(ctx context.Context, doc documents.Document) error {
			return send(ctx, &pb.DownloadFileResponse{
				Payload: &pb.DownloadFileResponse_Metadata{Metadata: fileMetadata(doc)},
			})
		}, func(ctx context.Context, data []byte) error {
			return send(ctx, &pb.DownloadFileResponse{Payload: &pb.DownloadFileResponse_Data{Data: data}})
		}))
}
