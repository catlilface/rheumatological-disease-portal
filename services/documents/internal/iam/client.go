package iam

import (
	"context"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"encoding/hex"
	"errors"
	"os"
	"path/filepath"
	"time"

	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials"
	"google.golang.org/grpc/status"

	"portal/documents/internal/documents"
	common "portal/documents/internal/gen/commonv1"
	pb "portal/documents/internal/gen/iamv1"
)

type Client struct{ rpc pb.IamServiceClient }

func New(conn grpc.ClientConnInterface) Client {
	return Client{rpc: pb.NewIamServiceClient(conn)}
}

func Dial(address, serverName, tlsDir string) (Client, *grpc.ClientConn, error) {
	cert, err := tls.LoadX509KeyPair(filepath.Join(tlsDir, "tls.crt"), filepath.Join(tlsDir, "tls.key"))
	if err != nil {
		return Client{}, nil, err
	}
	ca, err := os.ReadFile(filepath.Join(tlsDir, "ca.crt"))
	if err != nil {
		return Client{}, nil, err
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(ca) {
		return Client{}, nil, errors.New("invalid IAM CA certificate")
	}
	conn, err := grpc.NewClient(address, grpc.WithTransportCredentials(credentials.NewTLS(&tls.Config{
		MinVersion: tls.VersionTLS12, ServerName: serverName, RootCAs: roots,
		Certificates: []tls.Certificate{cert},
	})))
	if err != nil {
		return Client{}, nil, err
	}
	return New(conn), conn, nil
}

func (c Client) Check(ctx context.Context, actor documents.Actor, doc documents.Document, action string) (time.Time, error) {
	var requestID [16]byte
	if _, err := rand.Read(requestID[:]); err != nil {
		return time.Time{}, err
	}
	requestID[6] = requestID[6]&0x0f | 0x40
	requestID[8] = requestID[8]&0x3f | 0x80
	id := hex.EncodeToString(requestID[:])
	correlationID := id[:8] + "-" + id[8:12] + "-" + id[12:16] + "-" + id[16:20] + "-" + id[20:]
	// Missing records still get a denied IAM decision and an audit entry.
	target, version := doc.ResultID, doc.ResultVersion
	if target == "" {
		target, version = doc.ID, 1
	}
	kind := "result"
	if doc.Doctor {
		kind = "doctor_report"
		target = doc.ID
	}
	if action == "getOperation" && !doc.Doctor {
		kind = "report_operation"
		target = doc.ID
	}
	decision, err := c.rpc.CheckAccess(ctx, &pb.CheckAccessRequest{
		Context: &common.RequestContext{
			RequestId: correlationID,
			Actor:     &common.ActorContext{SubjectId: actor.SubjectID, SessionId: actor.SessionID},
		},
		Action: action, AccessToken: actor.Token, ResourceOwnerSubjectId: doc.OwnerID,
		Resource: &common.ResourceReference{ResourceType: kind, ResourceId: target, Version: &version},
	})
	return validDecision(decision, err)
}
func validDecision(decision *pb.AccessDecision, err error) (time.Time, error) {
	if status.Code(err) == codes.InvalidArgument || status.Code(err) == codes.PermissionDenied ||
		status.Code(err) == codes.Unauthenticated || status.Code(err) == codes.NotFound {
		return time.Time{}, documents.ErrDenied
	}
	if err != nil {
		return time.Time{}, err
	}
	if !decision.GetAllowed() {
		return time.Time{}, documents.ErrDenied
	}
	evaluated, expires := decision.GetEvaluatedAt(), decision.GetExpiresAt()
	if evaluated.CheckValid() != nil || expires.CheckValid() != nil ||
		!expires.AsTime().After(evaluated.AsTime()) ||
		expires.AsTime().Sub(evaluated.AsTime()) > 5*time.Second || !expires.AsTime().After(time.Now()) {
		return time.Time{}, errors.New("invalid IAM decision expiry")
	}
	return expires.AsTime(), nil
}
