package content

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"os"
	"path/filepath"
	"time"

	"github.com/google/uuid"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/types/known/timestamppb"
	common "portal/bff/internal/gen/commonv1"
	commands "portal/bff/internal/gen/contentcommandsv1"
	api "portal/bff/internal/gen/contentgrpcv1"
	pb "portal/bff/internal/gen/contentv1"
	"portal/bff/internal/models"
	"portal/bff/internal/service"
)

type Client struct {
	rpc      api.ContentQueryServiceClient
	conn     *grpc.ClientConn
	Commands *Sender
}

func Dial(target, dir string) (*Client, error) {
	cert, err := tls.LoadX509KeyPair(filepath.Join(dir, "tls.crt"), filepath.Join(dir, "tls.key"))
	if err != nil {
		return nil, err
	}
	pem, err := os.ReadFile(filepath.Join(dir, "ca.crt"))
	if err != nil {
		return nil, err
	}
	ca := x509.NewCertPool()
	if !ca.AppendCertsFromPEM(pem) {
		return nil, errors.New("invalid Content CA")
	}
	conn, err := grpc.NewClient(target, grpc.WithTransportCredentials(credentials.NewTLS(&tls.Config{MinVersion: tls.VersionTLS12, RootCAs: ca, Certificates: []tls.Certificate{cert}})), grpc.WithDisableRetry())
	if err != nil {
		return nil, err
	}
	return &Client{rpc: api.NewContentQueryServiceClient(conn), conn: conn}, nil
}
func (c *Client) Close() error { return c.conn.Close() }
func unavailable() error       { return models.Fail(models.Unavailable, "CONTENT_UNAVAILABLE") }
func readError(err error) error {
	switch status.Code(err) {
	case codes.NotFound:
		return models.NotFound()
	case codes.InvalidArgument:
		return models.Fail(models.Invalid, "VALIDATION_ERROR")
	case codes.Unauthenticated:
		return models.Fail(models.Unauthenticated, "SESSION_REQUIRED")
	case codes.PermissionDenied:
		return models.Fail(models.Forbidden, "EDITORIAL_ACCESS_REQUIRED")
	default:
		return unavailable()
	}
}
func count(v uint64) (int, error) {
	if v > uint64(^uint(0)>>1) {
		return 0, unavailable()
	}
	return int(v), nil
}
func instant(t *timestamppb.Timestamp) string {
	if t == nil {
		return ""
	}
	return t.AsTime().UTC().Format(time.RFC3339Nano)
}
func sources(items []*pb.Source) []models.Source {
	rows := make([]models.Source, 0, len(items))
	for _, s := range items {
		rows = append(rows, models.Source{Title: s.GetTitle(), URL: s.GetUrl()})
	}
	return rows
}
func reviewed(title string, version uint64, reviewer *pb.Reviewer, published *timestamppb.Timestamp) (models.Reviewed, error) {
	v, e := count(version)
	if e != nil || v == 0 || reviewer.GetDisplayName() == "" || published == nil || published.CheckValid() != nil {
		return models.Reviewed{}, unavailable()
	}
	r := models.Reviewed{Title: title, Version: v, PublishedAt: instant(published)}
	r.Reviewer.Name = reviewer.DisplayName
	return r, nil
}
func summary(a *pb.ArticleSummary) (models.Summary, error) {
	r, e := reviewed(a.GetTitle(), a.GetReference().GetVersion(), a.GetReviewer(), a.GetPublishedAt())
	return models.Summary{Reviewed: r, Slug: a.GetSlug(), Section: a.GetSection(), Summary: a.GetSummary(), Tag: a.GetDiseaseTag()}, e
}
func (c *Client) ReadArticle(ctx context.Context, slug string) (models.Article, error) {
	a, e := c.rpc.GetPublishedArticle(ctx, &api.GetPublishedArticleRequest{Slug: slug})
	if e != nil {
		return models.Article{}, readError(e)
	}
	r, e := reviewed(a.GetContent().GetTitle(), a.GetReference().GetVersion(), a.GetReviewer(), a.GetPublishedAt())
	if e != nil {
		return models.Article{}, e
	}
	b := a.GetContent()
	return models.Article{Summary: models.Summary{Reviewed: r, Slug: b.GetSlug(), Section: b.GetSection(), Summary: b.GetSummary(), Tag: b.GetDiseaseTag()}, Template: b.GetTemplateVersion(), Body: b.GetBodyMarkdown(), Sources: sources(b.GetSources())}, nil
}
func (c *Client) ReadList(ctx context.Context, tag, section *string, w models.Window) (models.Page[models.Summary], error) {
	offset := uint64(w.Offset)
	request := &api.ListPublishedArticlesRequest{DiseaseTag: tag, Section: section, Page: &common.PageRequest{PageSize: int32(w.Limit), Offset: &offset}}
	a, e := c.rpc.ListPublishedArticles(ctx, request)
	if e != nil {
		return models.Page[models.Summary]{}, readError(e)
	}
	if a.Total == nil {
		return models.Page[models.Summary]{}, unavailable()
	}
	total, e := count(*a.Total)
	if e != nil {
		return models.Page[models.Summary]{}, e
	}
	result := models.Page[models.Summary]{Items: []models.Summary{}, Total: total, Limit: w.Limit, Offset: w.Offset}
	for _, row := range a.Articles {
		s, e := summary(row)
		if e != nil {
			return result, e
		}
		result.Items = append(result.Items, s)
	}
	return result, nil
}
func (c *Client) ReadDoctorRoute(ctx context.Context) (models.DoctorRoute, error) {
	a, e := c.rpc.GetDoctorRoute(ctx, &api.GetDoctorRouteRequest{})
	if e != nil {
		return models.DoctorRoute{}, readError(e)
	}
	r, e := reviewed(a.GetTitle(), a.GetVersion(), a.GetReviewer(), a.GetPublishedAt())
	return models.DoctorRoute{Reviewed: r, Body: a.GetBodyMarkdown(), Sources: sources(a.GetSources())}, e
}
func private(ctx context.Context, l *service.Login) (context.Context, *common.RequestContext) {
	ctx = metadata.NewOutgoingContext(ctx, metadata.Pairs("cookie", "portal_session="+l.Access))
	return ctx, &common.RequestContext{RequestId: uuid.Must(uuid.NewV7()).String(), Actor: &common.ActorContext{SubjectId: l.Actor.ID, SessionId: l.SessionID}}
}
func body(b *pb.ArticleBody) models.ContentRevisionBody {
	kind := "article"
	if b.GetKind() == pb.MaterialKind_MATERIAL_KIND_DOCTOR_ROUTE {
		kind = "doctor_route"
	}
	result := models.ContentRevisionBody{
		Kind: kind, Slug: b.GetSlug(), EditorialCode: b.GetEditorialCode(),
		Section: b.GetSection(), DiseaseTag: b.GetDiseaseTag(), Title: b.GetTitle(), Summary: b.GetSummary(),
		BodyMarkdown: b.GetBodyMarkdown(), Sources: sources(b.GetSources()), TemplateVersion: b.GetTemplateVersion()}
	if version := b.GetSourceVersion(); version != "" {
		result.SourceVersion = &version
	}
	return result
}
func revision(a *pb.Article) (models.MaterialRevision, error) {
	v, e := count(a.GetReference().GetVersion())
	if e != nil {
		return models.MaterialRevision{}, e
	}
	states := map[pb.ReviewStatus]string{pb.ReviewStatus_REVIEW_STATUS_DRAFT: "draft", pb.ReviewStatus_REVIEW_STATUS_UNDER_REVIEW: "under_review", pb.ReviewStatus_REVIEW_STATUS_APPROVED: "approved", pb.ReviewStatus_REVIEW_STATUS_PUBLISHED: "published"}
	states[pb.ReviewStatus_REVIEW_STATUS_REJECTED] = "rejected"
	state, ok := states[a.GetStatus()]
	if !ok || v == 0 || a.Content == nil {
		return models.MaterialRevision{}, unavailable()
	}
	r := models.MaterialRevision{MaterialID: a.Reference.ArticleId, Version: v, Status: state, Content: body(a.Content), AuthorID: a.AuthorId, ReviewedAt: instant(a.ReviewedAt), PublishedAt: instant(a.PublishedAt), UpdatedAt: instant(a.UpdatedAt)}
	r.RejectionReason = a.GetRejectionReason()
	if a.Reviewer != nil {
		r.Reviewer = &models.MaterialReviewer{SubjectID: a.Reviewer.SubjectId, DisplayName: a.Reviewer.DisplayName}
	}
	return r, nil
}
func (c *Client) AuthorContent(ctx context.Context, l *service.Login, author string, w models.Window, filter models.AuthorContentFilter) (any, error) {
	ctx, req := private(ctx, l)
	page, err := c.rpc.ListAuthorContent(ctx, &api.AuthorContentRequest{Context: req, AuthorId: author, Limit: uint32(w.Limit), Offset: uint64(w.Offset), EditorialOnly: filter.EditorialOnly, Status: filter.Status})
	if err != nil {
		return nil, readError(err)
	}
	return page.AsMap(), nil
}

func (c *Client) ReviewQueue(ctx context.Context, l *service.Login, w models.Window) (models.Page[models.ReviewQueueItem], error) {
	page := models.Page[models.ReviewQueueItem]{Items: []models.ReviewQueueItem{}, Limit: w.Limit, Offset: w.Offset}
	ctx, req := private(ctx, l)
	p, err := c.rpc.ListReviewQueue(ctx, &api.ReviewQueueRequest{Context: req, Limit: uint32(w.Limit), Offset: uint64(w.Offset)})
	if err != nil {
		return page, readError(err)
	}
	page.Total, err = count(p.Total)
	if err != nil {
		return page, err
	}
	for _, x := range p.Items {
		page.Items = append(page.Items, models.ReviewQueueItem{ID: x.MaterialId, Title: x.Title, Status: x.Status})
	}
	return page, nil
}

func (c *Client) Current(ctx context.Context, l *service.Login, id string) (models.MaterialRevision, error) {
	ctx, request := private(ctx, l)
	a, e := c.rpc.GetCurrentArticle(ctx, &api.GetCurrentArticleRequest{Context: request, ArticleId: id})
	if e != nil {
		return models.MaterialRevision{}, readError(e)
	}
	return revision(a)
}
func (c *Client) Revision(ctx context.Context, l *service.Login, id string, v int) (models.MaterialRevision, error) {
	ctx, request := private(ctx, l)
	a, e := c.rpc.GetArticle(ctx, &api.GetArticleRequest{Context: request, Article: &pb.ArticleReference{ArticleId: id, Version: uint64(v)}})
	if e != nil {
		return models.MaterialRevision{}, readError(e)
	}
	return revision(a)
}
func (c *Client) Operation(ctx context.Context, l *service.Login, id string) (models.Operation, error) {
	ctx, request := private(ctx, l)
	a, e := c.rpc.GetOperation(ctx, &common.GetOperationRequest{Context: request, OperationId: id})
	if e != nil {
		return models.Operation{}, readError(e)
	}
	states := map[common.OperationState]string{common.OperationState_OPERATION_STATE_PENDING: "pending", common.OperationState_OPERATION_STATE_PROCESSING: "processing", common.OperationState_OPERATION_STATE_SUCCEEDED: "succeeded", common.OperationState_OPERATION_STATE_REJECTED: "rejected", common.OperationState_OPERATION_STATE_FAILED: "failed"}
	state, ok := states[a.GetState()]
	if !ok || a.UpdatedAt == nil || a.UpdatedAt.CheckValid() != nil {
		return models.Operation{}, unavailable()
	}
	op := models.Operation{ID: a.OperationId, State: state, Resources: []models.Resource{}, UpdatedAt: a.UpdatedAt.AsTime()}
	for _, r := range a.Resources {
		v, e := count(r.GetVersion())
		if e != nil {
			return op, e
		}
		op.Resources = append(op.Resources, models.Ref(r.ResourceType, r.ResourceId, v))
	}
	if a.Error != nil {
		op.Error = &models.Problem{Code: a.Error.Code, Message: a.Error.Message}
	}
	return op, nil
}
func protobufBody(b models.ContentBody) *pb.ArticleBody {
	kind := pb.MaterialKind_MATERIAL_KIND_ARTICLE
	if b.Kind == "doctor_route" {
		kind = pb.MaterialKind_MATERIAL_KIND_DOCTOR_ROUTE
	}
	r := &pb.ArticleBody{Kind: kind, Slug: b.Slug, EditorialCode: b.EditorialCode, SourceVersion: b.SourceVersion, Section: b.Section, DiseaseTag: b.DiseaseTag, Title: b.Title, Summary: b.Summary, BodyMarkdown: b.BodyMarkdown, TemplateVersion: b.TemplateVersion}
	for _, s := range b.Sources {
		r.Sources = append(r.Sources, &pb.Source{Title: s.Title, Url: s.URL})
	}
	return r
}
func (c *Client) Send(ctx context.Context, l *service.Login, key, action, id string, v int, b models.ContentBody, reason string) (service.OperationKey, error) {
	role := "admin"
	if action == "create" || action == "update" || action == "submit" {
		role = "editor"
	}
	if len(l.Roles) != 1 || l.Roles[0] != role {
		return service.OperationKey{}, models.Fail(models.Forbidden, "EDITORIAL_ROLE_REQUIRED")
	}
	if c.Commands == nil {
		return service.OperationKey{}, unavailable()
	}
	kind := b.Kind
	savedEntity, saved, err := c.Commands.ReservedEntity(l.Actor.ID, key)
	if err != nil {
		return service.OperationKey{}, unavailable()
	}
	if saved && savedEntity != "knowledge_article" && savedEntity != "doctor_route" {
		return service.OperationKey{}, models.Fail(models.Conflict, "IDEMPOTENCY_KEY_REUSED")
	}
	if !saved && l.PublicationRestriction.Active && role == "editor" {
		return service.OperationKey{}, models.Fail(models.Forbidden, "PUBLICATION_BANNED")
	}
	if action != "create" && !saved {
		// Kind is immutable and the first revision survives deletion. Resolve only
		// identity here; Content must persist the outcome of an expected-version conflict.
		r, e := c.Revision(ctx, l, id, 1)
		if e != nil {
			return service.OperationKey{}, e
		}
		kind = r.Content.Kind
	}
	entity := "knowledge_article"
	if kind == "doctor_route" {
		entity = "doctor_route"
	}
	if saved && action != "create" {
		entity = savedEntity
	}
	ref := &pb.ArticleReference{ArticleId: id, Version: uint64(v)}
	cmd := &commands.ContentCommand{}
	switch action {
	case "create":
		cmd.Payload = &commands.ContentCommand_Create{Create: &commands.CreateArticle{Content: protobufBody(b)}}
	case "update":
		cmd.Payload = &commands.ContentCommand_Update{Update: &commands.UpdateArticle{ExpectedArticle: ref, Content: protobufBody(b)}}
	case "submit":
		cmd.Payload = &commands.ContentCommand_SubmitForReview{SubmitForReview: &commands.SubmitArticleForReview{ExpectedArticle: ref}}
	case "approve":
		cmd.Payload = &commands.ContentCommand_Approve{Approve: &commands.ApproveArticle{ExpectedArticle: ref}}
	case "reject":
		cmd.Payload = &commands.ContentCommand_Reject{Reject: &commands.RejectArticle{ExpectedArticle: ref, Reason: reason}}
	case "publish":
		cmd.Payload = &commands.ContentCommand_Publish{Publish: &commands.PublishArticle{ExpectedArticle: ref}}
	case "unpublish":
		cmd.Payload = &commands.ContentCommand_Unpublish{Unpublish: &commands.UnpublishArticle{ExpectedArticle: ref}}
	case "delete":
		cmd.Payload = &commands.ContentCommand_Delete{Delete: &commands.DeleteArticle{ExpectedArticle: ref}}
	default:
		return service.OperationKey{}, models.Fail(models.Invalid, "VALIDATION_ERROR")
	}
	check := func() error {
		if l.PublicationRestriction.Active && role == "editor" {
			return models.Fail(models.Forbidden, "PUBLICATION_BANNED")
		}
		return nil
	}
	receipt, e := c.Commands.SubmitChecked(ctx, Actor{SubjectID: l.Actor.ID, SessionID: l.SessionID}, key, entity, cmd, check)
	if errors.Is(e, ErrUnavailable) {
		e = unavailable()
	}
	return service.OperationKey{Actor: l.Actor.ID, Owner: "content", ID: receipt.OperationID}, e
}
