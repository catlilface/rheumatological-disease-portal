// Package screening adapts the authoritative Screening owner; it never scores answers.
package screening

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"encoding/json"
	"errors"
	"os"
	"path/filepath"
	"strings"

	"github.com/twmb/franz-go/pkg/kgo"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"
	common "portal/bff/internal/gen/commonv1"
	api "portal/bff/internal/gen/screeninggrpcv1"
	pb "portal/bff/internal/gen/screeningv1"
	"portal/bff/internal/models"
	"portal/bff/internal/repo/content"
)

type Client struct {
	rpc      api.ScreeningQueryServiceClient
	conn     *grpc.ClientConn
	producer *kgo.Client
	key      []byte
	journal  content.IntentJournal
}

func Open(journal content.IntentJournal, brokers string) (*Client, error) {
	dir := "/run/iam-tls"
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
		return nil, errors.New("invalid Screening CA")
	}
	key, err := content.ReadCommandKey("/run/screening-command-auth/key")
	if err != nil {
		return nil, err
	}
	conn, err := grpc.NewClient("screening:50051", grpc.WithTransportCredentials(credentials.NewTLS(&tls.Config{MinVersion: tls.VersionTLS12, RootCAs: ca, Certificates: []tls.Certificate{cert}})))
	if err != nil {
		return nil, err
	}
	producer, err := kgo.NewClient(kgo.SeedBrokers(strings.Split(brokers, ",")...), kgo.AllowAutoTopicCreation())
	if err != nil {
		conn.Close()
		return nil, err
	}
	return &Client{api.NewScreeningQueryServiceClient(conn), conn, producer, key, journal}, nil
}
func (c *Client) Close() { c.producer.Close(); c.conn.Close() }
func unavailable() error { return models.Fail(models.Unavailable, "SCREENING_UNAVAILABLE") }
func failure(err error) error {
	switch status.Code(err) {
	case codes.NotFound:
		return models.NotFound()
	case codes.PermissionDenied:
		return models.Fail(models.Forbidden, "ACCESS_DENIED")
	case codes.Unauthenticated:
		return models.Fail(models.Unauthenticated, "SESSION_REQUIRED")
	case codes.FailedPrecondition:
		return models.Fail(models.Conflict, "RESULT_NOT_READY")
	default:
		return unavailable()
	}
}
func private(ctx context.Context, l *models.Login) (context.Context, *common.RequestContext) {
	return metadata.AppendToOutgoingContext(ctx, "cookie", "portal_session="+l.Access), &common.RequestContext{Actor: &common.ActorContext{SubjectId: l.Actor.ID, SessionId: l.SessionID}}
}
func (c *Client) Survey(ctx context.Context, id string, version *string) (s models.Survey, err error) {
	if c == nil {
		return s, unavailable()
	}
	if id == "current" {
		id = ""
	}
	p, e := c.rpc.GetSurvey(ctx, &api.GetSurveyRequest{SurveyId: id, WeightsVersion: version})
	if e != nil {
		return s, failure(e)
	}
	raw, e := json.Marshal(p.Definition.AsMap())
	if e != nil {
		return s, unavailable()
	}
	if json.Unmarshal(raw, &s) != nil {
		return s, unavailable()
	}
	s.SurveyMeta = models.SurveyMeta{SurveyID: p.Reference.SurveyId, WeightsVersion: p.Reference.WeightsVersion, DisclaimerVersion: p.DisclaimerVersion, Disclaimer: p.Disclaimer}
	s.ThresholdsStatus = "draft"
	s.Scoring.RedFlagOverrides = true // The owner always preserves matched red flags.
	s.Confirmation = "Я понимаю, что это не медицинская услуга и не диагноз"
	if s.UrgentNotice == "" {
		s.UrgentNotice = "Обнаружен красный флаг. Посмотрите результат скрининга."
	}
	flags := map[string]bool{}
	for _, rule := range p.Definition.Fields["scoring"].GetStructValue().GetFields()["red_flags"].GetListValue().GetValues() {
		flags[rule.GetStructValue().GetFields()["when"].GetStructValue().GetFields()["question_code"].GetStringValue()] = true
	}
	for i, b := range s.Blocks {
		for j, q := range b.Questions {
			s.Blocks[i].Questions[j].RedFlag = flags[q.Code]
			if flags[q.Code] {
				s.Blocks[i].RedFlag = true
				s.Blocks[i].Interrupt = true
			}
		}
		if b.Title == "" {
			s.Blocks[i].Title = b.Code
		}
	}
	return s, nil
}
func answer(a *pb.ScreeningAnswer) models.AnswerValue {
	var value any
	switch v := a.Value.(type) {
	case *pb.ScreeningAnswer_BooleanValue:
		value = v.BooleanValue
	case *pb.ScreeningAnswer_ChoiceValue:
		value = v.ChoiceValue
	}
	raw, _ := json.Marshal(value)
	return models.AnswerValue{Code: a.QuestionCode, Value: raw}
}
func ref(r *pb.ResultReference) models.ResultRef {
	return models.ResultRef{ID: r.ResultId, Version: int(r.Version)}
}
func (c *Client) Session(ctx context.Context, l *models.Login, id string) (*models.Session, error) {
	if c == nil {
		return nil, unavailable()
	}
	ctx, q := private(ctx, l)
	p, e := c.rpc.GetSession(ctx, &api.GetSessionRequest{Context: q, SessionId: id})
	if e != nil {
		return nil, failure(e)
	}
	if p.GetSubjectId() != l.Actor.ID || p.GetSessionId() != id || p.GetSurvey() == nil {
		return nil, unavailable()
	}
	s := &models.Session{SurveyMeta: models.SurveyMeta{SurveyID: p.Survey.SurveyId, WeightsVersion: p.Survey.WeightsVersion, Disclaimer: p.Disclaimer, DisclaimerVersion: p.DisclaimerVersion}, ID: p.SessionId, Version: int(p.Version), Status: strings.ToLower(strings.TrimPrefix(p.Status.String(), "SESSION_STATUS_")), Interrupted: p.InterruptedByRedFlag, Answers: []models.AnswerValue{}}
	for _, a := range p.Answers {
		s.Answers = append(s.Answers, answer(a.Answer))
	}
	if p.Result != nil {
		r := ref(p.Result)
		s.Result = &r
	}
	return s, nil
}
func result(p *pb.ScreeningResult) models.Result {
	r := models.Result{SurveyMeta: models.SurveyMeta{SurveyID: p.Survey.SurveyId, WeightsVersion: p.Survey.WeightsVersion, Disclaimer: p.Disclaimer, DisclaimerVersion: p.DisclaimerVersion}, ResultRef: ref(p.Reference), ScreeningID: p.SessionId, ThresholdsStatus: "draft", Risk: strings.ToLower(strings.TrimPrefix(p.Level.String(), "SCREENING_LEVEL_")), RedFlag: len(p.RedFlagCodes) > 0, Flags: append([]string{}, p.RedFlagCodes...), Complete: p.ScoringComplete, Blocks: map[string]int{}, Contributions: []models.Contribution{}, Recommendations: []models.Recommendation{}}
	if p.TotalScore != nil {
		i := int(*p.TotalScore)
		r.Score = &i
	}
	for k, v := range p.BlockScores {
		r.Blocks[k] = int(v)
	}
	for _, a := range p.ContributingAnswers {
		r.Contributions = append(r.Contributions, models.Contribution{AnswerValue: answer(a.Answer), Block: a.BlockCode, Weight: int(a.WeightedScore), Label: a.Label})
	}
	for _, v := range p.Recommendations {
		r.Recommendations = append(r.Recommendations, models.Recommendation{Code: v.Code, Text: v.Text})
	}
	return r
}
func (c *Client) Exact(ctx context.Context, l *models.Login, r models.ResultRef) (models.Result, error) {
	if c == nil {
		return models.Result{}, unavailable()
	}
	ctx, q := private(ctx, l)
	p, e := c.rpc.GetResult(ctx, &api.GetResultRequest{Context: q, Result: &pb.ResultReference{ResultId: r.ID, Version: uint64(r.Version)}})
	if e != nil {
		return models.Result{}, failure(e)
	}
	if p.GetSubjectId() != l.Actor.ID || p.GetReference().GetResultId() != r.ID || p.GetReference().GetVersion() != uint64(r.Version) || p.GetSurvey() == nil {
		return models.Result{}, unavailable()
	}
	return result(p), nil
}
func (c *Client) Latest(ctx context.Context, l *models.Login, id string) (models.Result, error) {
	if c == nil {
		return models.Result{}, unavailable()
	}
	ctx, q := private(ctx, l)
	p, e := c.rpc.GetSessionResult(ctx, &api.GetSessionResultRequest{Context: q, SessionId: id})
	if e != nil {
		return models.Result{}, failure(e)
	}
	if p.GetSubjectId() != l.Actor.ID || p.GetSessionId() != id || p.GetReference() == nil || p.GetSurvey() == nil {
		return models.Result{}, unavailable()
	}
	return result(p), nil
}
func (c *Client) History(ctx context.Context, l *models.Login, w models.Window) (models.Page[models.Result], error) {
	page := models.Page[models.Result]{Limit: w.Limit, Offset: w.Offset, Items: []models.Result{}}
	if c == nil {
		return page, unavailable()
	}
	ctx, q := private(ctx, l)
	p, e := c.rpc.ListResults(ctx, &api.ListResultsRequest{Context: q, Limit: uint32(w.Limit), Offset: uint64(w.Offset)})
	if e != nil {
		return page, failure(e)
	}
	page.Total = int(p.Total)
	for _, v := range p.Items {
		if v.GetSubjectId() != l.Actor.ID || v.GetReference() == nil || v.GetSurvey() == nil {
			return models.Page[models.Result]{}, unavailable()
		}
		page.Items = append(page.Items, result(v))
	}
	return page, nil
}
func (c *Client) Operation(ctx context.Context, l *models.Login, id string) (models.Operation, error) {
	var op models.Operation
	if c == nil {
		return op, unavailable()
	}
	ctx, q := private(ctx, l)
	p, e := c.rpc.GetOperation(ctx, &common.GetOperationRequest{Context: q, OperationId: id})
	if status.Code(e) == codes.PermissionDenied {
		return op, models.NotFound()
	}
	if e != nil {
		return op, failure(e)
	}
	if p.GetOperationId() != id || p.UpdatedAt == nil {
		return op, unavailable()
	}
	op = models.Operation{ID: p.OperationId, State: strings.ToLower(strings.TrimPrefix(p.State.String(), "OPERATION_STATE_")), UpdatedAt: p.UpdatedAt.AsTime(), Resources: []models.Resource{}}
	for _, r := range p.Resources {
		kind := map[string]string{"screening_session": "screening", "screening_result": "result", "questionnaire_version": "questionnaire_version"}[r.ResourceType]
		if kind == "" {
			return op, unavailable()
		}
		op.Resources = append(op.Resources, models.Ref(kind, r.ResourceId, int(r.GetVersion())))
	}
	if p.Error != nil {
		op.Error = &models.Problem{Code: p.Error.Code, Message: p.Error.Message}
	}
	return op, nil
}
