package iam

import (
	"context"
	"errors"
	"net"
	"testing"
	"time"

	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/test/bufconn"
	"google.golang.org/protobuf/types/known/timestamppb"

	"portal/documents/internal/documents"
	pb "portal/documents/internal/gen/iamv1"
)

type policy struct {
	pb.UnimplementedIamServiceServer
}

func (policy) CheckAccess(_ context.Context, req *pb.CheckAccessRequest) (*pb.AccessDecision, error) {
	now := time.Now()
	allowed := req.GetContext().GetActor().GetSubjectId() == req.GetResourceOwnerSubjectId() &&
		req.GetContext().GetActor().GetSessionId() == "session" && req.GetAccessToken() == "token" &&
		req.GetResource().GetResourceId() == "result" && req.GetResource().GetVersion() == 2 &&
		req.GetAction() == "downloadFile"
	return &pb.AccessDecision{
		Allowed: allowed, EvaluatedAt: timestamppb.New(now), ExpiresAt: timestamppb.New(now.Add(time.Second)),
	}, nil
}

func TestCheckAccessGRPC(t *testing.T) {
	listener := bufconn.Listen(64 * 1024)
	server := grpc.NewServer()
	pb.RegisterIamServiceServer(server, policy{})
	go server.Serve(listener)
	t.Cleanup(server.Stop)
	conn, err := grpc.NewClient("passthrough:///iam", grpc.WithTransportCredentials(insecure.NewCredentials()),
		grpc.WithContextDialer(func(context.Context, string) (net.Conn, error) { return listener.Dial() }))
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { _ = conn.Close() })
	client := New(conn)
	ctx, cancel := context.WithTimeout(context.Background(), 5*time.Second)
	defer cancel()
	actor := documents.Actor{SubjectID: "owner", SessionID: "session", Token: "token"}
	doc := documents.Document{ID: "file", OwnerID: "owner", ResultID: "result", ResultVersion: 2}
	expiry, err := client.Check(ctx, actor, doc, "downloadFile")
	if err != nil || !expiry.After(time.Now()) {
		t.Fatalf("expected live decision, got %v, %v", expiry, err)
	}
	doc.OwnerID = "another subject"
	if _, err := client.Check(ctx, actor, doc, "downloadFile"); !errors.Is(err, documents.ErrDenied) {
		t.Fatalf("expected deny, got %v", err)
	}
}
