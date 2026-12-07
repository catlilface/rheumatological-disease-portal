package content

import (
	"context"
	"encoding/json"
	"errors"
	"net"
	"portal/bff/internal/testpg"
	"testing"
	"time"

	"github.com/google/uuid"
	"github.com/twmb/franz-go/pkg/kgo"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials/insecure"
	"google.golang.org/grpc/status"
	"google.golang.org/grpc/test/bufconn"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/structpb"
	"google.golang.org/protobuf/types/known/timestamppb"
	commands "portal/bff/internal/gen/contentcommandsv1"
	api "portal/bff/internal/gen/contentgrpcv1"
	pb "portal/bff/internal/gen/contentv1"
	"portal/bff/internal/models"
	"portal/bff/internal/repo/archive"
	"portal/bff/internal/service"
)

type readServer struct {
	api.UnimplementedContentQueryServiceServer
	total         *uint64
	article       *pb.Article
	readError     error
	authorRequest *api.AuthorContentRequest
}

func (s *readServer) ListAuthorContent(_ context.Context, request *api.AuthorContentRequest) (*structpb.Struct, error) {
	s.authorRequest = proto.Clone(request).(*api.AuthorContentRequest)
	return structpb.NewStruct(map[string]any{"items": []any{}, "total": 0, "limit": 20, "offset": 40})
}

func TestAuthorMaterialListReusesOwnerQueryWithFiltersAndSession(t *testing.T) {
	server := &readServer{}
	client := testClient(t, server)
	login := &service.Login{Actor: &models.Actor{ID: uuid.Must(uuid.NewV7()).String()}, SessionID: uuid.Must(uuid.NewV7()).String(), Roles: []string{"editor"}}
	status := "rejected"
	_, err := client.AuthorContent(context.Background(), login, login.Actor.ID, models.Window{Limit: 20, Offset: 40}, models.AuthorContentFilter{EditorialOnly: true, Status: &status})
	if err != nil {
		t.Fatal(err)
	}
	r := server.authorRequest
	if r.AuthorId != login.Actor.ID || r.Context.Actor.SubjectId != login.Actor.ID || !r.EditorialOnly || r.GetStatus() != "rejected" || r.Offset != 40 {
		t.Fatalf("lost owner/filter/session: %v", r)
	}
}

func TestRejectedRevisionCarriesDecisionReason(t *testing.T) {
	id := uuid.Must(uuid.NewV7()).String()
	client := testClient(t, &readServer{article: &pb.Article{Reference: &pb.ArticleReference{ArticleId: id, Version: 3}, Content: &pb.ArticleBody{}, Status: pb.ReviewStatus_REVIEW_STATUS_REJECTED, RejectionReason: "Уточните источники."}})
	r, err := client.Current(context.Background(), &service.Login{Actor: &models.Actor{ID: id}}, id)
	if err != nil || r.Status != "rejected" || r.RejectionReason != "Уточните источники." {
		t.Fatalf("rejection metadata lost: %+v %v", r, err)
	}
}

func TestRejectionCommandKeepsReasonExpectedVersionAndReceipt(t *testing.T) {
	client := testClient(t, &readServer{})
	journal, err := archive.Open(testpg.DSN(t))
	if err != nil {
		t.Fatal(err)
	}
	defer journal.Close()
	broker := &acknowledgedBroker{}
	client.Commands, err = NewSender(journal, broker, "test.content.commands", []byte("0123456789abcdef0123456789abcdef"))
	if err != nil {
		t.Fatal(err)
	}
	login := &service.Login{Actor: &models.Actor{ID: uuid.Must(uuid.NewV7()).String()}, SessionID: uuid.Must(uuid.NewV7()).String(), Roles: []string{"admin"}}
	id, key := uuid.Must(uuid.NewV7()).String(), uuid.NewString()
	first, err := client.Send(context.Background(), login, key, "reject", id, 2, models.ContentBody{}, "Уточните источники.")
	if err != nil {
		t.Fatal(err)
	}
	replay, err := client.Send(context.Background(), login, key, "reject", id, 2, models.ContentBody{}, "Уточните источники.")
	if err != nil || first != replay || len(broker.records) != 1 {
		t.Fatalf("unstable rejection receipt: %v", err)
	}
	var cmd commands.ContentCommand
	if err := proto.Unmarshal(broker.records[0].Value, &cmd); err != nil {
		t.Fatal(err)
	}
	if cmd.GetReject().GetReason() != "Уточните источники." || cmd.GetReject().GetExpectedArticle().GetVersion() != 2 {
		t.Fatalf("lost rejection payload: %v", &cmd)
	}
	_, err = client.Send(context.Background(), login, key, "reject", id, 2, models.ContentBody{}, "Другая причина.")
	var problem *models.Problem
	if !errors.As(err, &problem) || problem.Code != "IDEMPOTENCY_KEY_REUSED" {
		t.Fatalf("reason changed on replay: %v", err)
	}
}

func (s *readServer) GetArticle(ctx context.Context, r *api.GetArticleRequest) (*pb.Article, error) {
	if s.readError != nil {
		return nil, s.readError
	}
	if s.article != nil {
		if !proto.Equal(r.Article, s.article.Reference) {
			return nil, status.Error(codes.NotFound, "revision absent")
		}
		return proto.Clone(s.article).(*pb.Article), nil
	}
	if r.GetArticle().GetVersion() != 1 {
		return nil, status.Error(codes.NotFound, "revision absent")
	}
	return &pb.Article{Reference: r.Article, Content: &pb.ArticleBody{Kind: pb.MaterialKind_MATERIAL_KIND_ARTICLE}, Status: pb.ReviewStatus_REVIEW_STATUS_DRAFT}, nil
}

func TestBannedEditorDeniesBeforeReadAndReplaysAcknowledgedEditorialIntent(t *testing.T) {
	server := &readServer{}
	client := testClient(t, server)
	journal, err := archive.Open(testpg.DSN(t))
	if err != nil {
		t.Fatal(err)
	}
	defer journal.Close()
	broker := &acknowledgedBroker{}
	client.Commands, err = NewSender(journal, broker, "test.content.commands", []byte("0123456789abcdef0123456789abcdef"))
	if err != nil {
		t.Fatal(err)
	}
	login := &service.Login{Actor: &models.Actor{ID: uuid.Must(uuid.NewV7()).String()}, SessionID: uuid.Must(uuid.NewV7()).String(), Roles: []string{"editor"}}
	id, key := uuid.Must(uuid.NewV7()).String(), uuid.NewString()
	first, err := client.Send(context.Background(), login, key, "submit", id, 1, models.ContentBody{}, "")
	if err != nil {
		t.Fatal(err)
	}
	login.PublicationRestriction.Active = true
	server.readError = status.Error(codes.NotFound, "absent")
	for _, action := range []string{"update", "submit"} {
		_, err := client.Send(context.Background(), login, uuid.NewString(), action, id, 1, models.ContentBody{}, "")
		var problem *models.Problem
		if !errors.As(err, &problem) || problem.Code != "PUBLICATION_BANNED" {
			t.Fatalf("resource read hid ban: %v", err)
		}
	}
	server.readError = status.Error(codes.Unavailable, "offline")
	replay, err := client.Send(context.Background(), login, key, "submit", id, 1, models.ContentBody{}, "")
	if err != nil || replay != first || len(broker.records) != 1 {
		t.Fatalf("read outage prevented receipt replay: %v", err)
	}
	_, err = client.Send(context.Background(), login, key, "submit", id, 2, models.ContentBody{}, "")
	var problem *models.Problem
	if !errors.As(err, &problem) || problem.Code != "IDEMPOTENCY_KEY_REUSED" {
		t.Fatalf("replay lost payload validation: %v", err)
	}
}
func (s *readServer) GetCurrentArticle(ctx context.Context, r *api.GetCurrentArticleRequest) (*pb.Article, error) {
	if s.article == nil || r.ArticleId != s.article.Reference.ArticleId {
		return nil, status.Error(codes.NotFound, "material absent")
	}
	return proto.Clone(s.article).(*pb.Article), nil
}
func (s *readServer) ListPublishedArticles(context.Context, *api.ListPublishedArticlesRequest) (*api.ListPublishedArticlesResponse, error) {
	return &api.ListPublishedArticlesResponse{Total: s.total}, nil
}
func testClient(t *testing.T, s *readServer) *Client {
	t.Helper()
	listener := bufconn.Listen(1 << 20)
	server := grpc.NewServer()
	api.RegisterContentQueryServiceServer(server, s)
	go func() { _ = server.Serve(listener) }()
	t.Cleanup(server.Stop)
	conn, e := grpc.NewClient("passthrough:///content-test", grpc.WithTransportCredentials(insecure.NewCredentials()), grpc.WithContextDialer(func(context.Context, string) (net.Conn, error) { return listener.Dial() }))
	if e != nil {
		t.Fatal(e)
	}
	t.Cleanup(func() { conn.Close() })
	return &Client{rpc: api.NewContentQueryServiceClient(conn), conn: conn}
}

type acknowledgedBroker struct{ records []*kgo.Record }

func (b *acknowledgedBroker) ProduceSync(_ context.Context, records ...*kgo.Record) kgo.ProduceResults {
	b.records = append(b.records, records...)
	results := kgo.ProduceResults{}
	for _, r := range records {
		results = append(results, kgo.ProduceResult{Record: r})
	}
	return results
}
func TestCommandExpectedVersionIsValidatedByContentOwner(t *testing.T) {
	client := testClient(t, &readServer{})
	journal, e := archive.Open(testpg.DSN(t))
	if e != nil {
		t.Fatal(e)
	}
	defer journal.Close()
	broker := &acknowledgedBroker{}
	client.Commands, e = NewSender(journal, broker, "test.content.commands", []byte("0123456789abcdef0123456789abcdef"))
	if e != nil {
		t.Fatal(e)
	}
	login := &service.Login{Actor: &models.Actor{ID: uuid.Must(uuid.NewV7()).String()}, SessionID: uuid.Must(uuid.NewV7()).String(), Roles: []string{"editor"}, Access: "private-access-token"}
	id, key := uuid.Must(uuid.NewV7()).String(), uuid.NewString()
	receipt, e := client.Send(context.Background(), login, key, "submit", id, 99, models.ContentBody{}, "")
	if e != nil {
		t.Fatalf("BFF rejected expected version before the owner: %v", e)
	}
	if receipt.ID == "" || len(broker.records) != 1 {
		t.Fatal("missing acknowledged command")
	}
	var cmd commands.ContentCommand
	if e := proto.Unmarshal(broker.records[0].Value, &cmd); e != nil {
		t.Fatal(e)
	}
	if cmd.GetSubmitForReview().GetExpectedArticle().GetVersion() != 99 {
		t.Fatal("BFF replaced the client's expected version")
	}
	_, e = client.Send(context.Background(), login, key, "submit", id, 100, models.ContentBody{}, "")
	var problem *models.Problem
	if !errors.As(e, &problem) || problem.Code != "IDEMPOTENCY_KEY_REUSED" {
		t.Fatalf("changed version hid key conflict: %v", e)
	}
}
func TestPublicListRequiresExplicitOwnerTotal(t *testing.T) {
	client := testClient(t, &readServer{})
	_, e := client.ReadList(context.Background(), nil, nil, models.Window{Limit: 20})
	var problem *models.Problem
	if !errors.As(e, &problem) || problem.Kind != models.Unavailable {
		t.Fatal("missing total treated as empty catalogue")
	}
	zero := uint64(0)
	client = testClient(t, &readServer{total: &zero})
	page, e := client.ReadList(context.Background(), nil, nil, models.Window{Limit: 20, Offset: 100})
	if e != nil || page.Total != 0 || page.Items == nil || page.Offset != 100 {
		t.Fatal("explicit empty total lost")
	}
}

func TestEditorialReadRepresentsUnknownSourceVersionAsNull(t *testing.T) {
	for _, sourceVersion := range []string{"", "1.0"} {
		for _, current := range []bool{true, false} {
			name := "history/" + sourceVersion
			if current {
				name = "current/" + sourceVersion
			}
			t.Run(name, func(t *testing.T) {
				id := uuid.Must(uuid.NewV7()).String()
				article := &pb.Article{Reference: &pb.ArticleReference{ArticleId: id, Version: 1},
					Content: &pb.ArticleBody{Kind: pb.MaterialKind_MATERIAL_KIND_ARTICLE, Slug: "legacy-material",
						EditorialCode: "LEGACY_MATERIAL", SourceVersion: sourceVersion, Section: "diseases",
						Title: "Preserved material", Summary: "Summary", BodyMarkdown: "Original text", TemplateVersion: "legacy",
						Sources: []*pb.Source{{Title: "Original source", Url: "https://example.org/source"}}},
					AuthorId: uuid.Must(uuid.NewV7()).String(), Status: pb.ReviewStatus_REVIEW_STATUS_DRAFT,
					UpdatedAt: timestamppb.New(time.Date(2026, 1, 1, 0, 0, 0, 0, time.UTC))}
				client := testClient(t, &readServer{article: article})
				login := &service.Login{Actor: &models.Actor{ID: uuid.Must(uuid.NewV7()).String()},
					SessionID: uuid.Must(uuid.NewV7()).String(), Roles: []string{"editor"}}
				var result models.MaterialRevision
				var err error
				if current {
					result, err = client.Current(context.Background(), login, id)
				} else {
					result, err = client.Revision(context.Background(), login, id, 1)
				}
				if err != nil {
					t.Fatal(err)
				}
				raw, err := json.Marshal(result)
				if err != nil {
					t.Fatal(err)
				}
				var response map[string]any
				if err := json.Unmarshal(raw, &response); err != nil {
					t.Fatal(err)
				}
				body := response["content"].(map[string]any)
				version, present := body["source_version"]
				if !present || (sourceVersion == "" && version != nil) || (sourceVersion != "" && version != sourceVersion) {
					t.Fatalf("source version %q must be an explicit unknown or its original string, got %v", sourceVersion, version)
				}
				if _, present := response["published_at"]; present {
					t.Fatal("read invented a publication date")
				}
			})
		}
	}
}
