package screening

import (
	"context"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/binary"
	"encoding/json"
	"errors"
	"github.com/google/uuid"
	"github.com/twmb/franz-go/pkg/kgo"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/timestamppb"
	common "portal/bff/internal/gen/commonv1"
	pb "portal/bff/internal/gen/screeningcommandsv1"
	model "portal/bff/internal/gen/screeningv1"
	"portal/bff/internal/models"
	"portal/bff/pkg/delivery"
)

const topic = "dev.screening.commands.v1"

func signature(key []byte, r *kgo.Record, header []byte) []byte {
	mac := hmac.New(sha256.New, key)
	mac.Write([]byte("rheuma.screening-command.v1\x00"))
	for _, part := range [][]byte{[]byte(r.Topic), r.Key, r.Value, header} {
		mac.Write(binary.BigEndian.AppendUint64(nil, uint64(len(part))))
		mac.Write(part)
	}
	return mac.Sum(nil)
}
func payload(action, id string, body []byte) (*pb.ScreeningCommand, int, error) {
	cmd := &pb.ScreeningCommand{}
	var revision models.Revision
	if err := json.Unmarshal(body, &revision); err != nil {
		return nil, 0, err
	}
	v := uint64(revision.Version)
	switch action {
	case "publishSurvey":
		var x struct {
			Definition string `json:"definition_json"`
			Version    string `json:"disclaimer_version"`
			Disclaimer string `json:"disclaimer"`
		}
		if err := json.Unmarshal(body, &x); err != nil || len(x.Definition) > 128<<10 {
			return nil, 0, errors.New("invalid publication")
		}
		cmd.Payload = &pb.ScreeningCommand_PublishSurvey{PublishSurvey: &pb.PublishSurvey{DefinitionJson: x.Definition, DisclaimerVersion: x.Version, Disclaimer: x.Disclaimer}}
	case "startScreening":
		var x models.Start
		if err := json.Unmarshal(body, &x); err != nil {
			return nil, 0, err
		}
		cmd.Payload = &pb.ScreeningCommand_Start{Start: &pb.StartScreening{Survey: &model.SurveyReference{SurveyId: x.SurveyID, WeightsVersion: x.Weights}, DisclaimerAccepted: x.Accepted, DisclaimerVersion: x.Disclaimer}}
	case "saveAnswer":
		var x models.Answer
		if err := json.Unmarshal(body, &x); err != nil {
			return nil, 0, err
		}
		a := &model.ScreeningAnswer{QuestionCode: x.Code}
		if string(x.Value) == "true" || string(x.Value) == "false" {
			a.Value = &model.ScreeningAnswer_BooleanValue{BooleanValue: string(x.Value) == "true"}
		} else {
			var choice string
			if json.Unmarshal(x.Value, &choice) != nil || choice == "" {
				return nil, 0, errors.New("invalid answer")
			}
			a.Value = &model.ScreeningAnswer_ChoiceValue{ChoiceValue: choice}
		}
		cmd.Payload = &pb.ScreeningCommand_SaveAnswer{SaveAnswer: &pb.SaveAnswer{SessionId: id, ExpectedSessionVersion: v, Answer: a}}
	case "completeScreening":
		cmd.Payload = &pb.ScreeningCommand_Complete{Complete: &pb.CompleteScreening{SessionId: id, ExpectedSessionVersion: v}}
	case "abandonScreening":
		cmd.Payload = &pb.ScreeningCommand_Abandon{Abandon: &pb.AbandonScreening{SessionId: id, ExpectedSessionVersion: v}}
	case "continueAfterRedFlag":
		cmd.Payload = &pb.ScreeningCommand_ContinueAfterRedFlag{ContinueAfterRedFlag: &pb.ContinueAfterRedFlag{SessionId: id, ExpectedSessionVersion: v}}
	default:
		return nil, 0, errors.New("unknown command")
	}
	return cmd, revision.Version, nil
}
func (c *Client) Send(ctx context.Context, l *models.Login, key, action, id string, body []byte) (models.OperationKey, error) {
	var receipt models.OperationKey
	if c == nil {
		return receipt, unavailable()
	}
	cmd, version, err := payload(action, id, body)
	if err != nil {
		return receipt, models.Fail(models.Invalid, "INVALID_COMMAND")
	}
	wire, err := proto.MarshalOptions{Deterministic: true}.Marshal(cmd)
	if err != nil {
		return receipt, unavailable()
	}
	fp := sha256.Sum256(append([]byte("screening\x00"), wire...))
	intent, err := c.journal.PrepareContentIntent(l.Actor.ID, key, fp, func() (models.ContentIntent, error) {
		cid, err := uuid.NewV7()
		if err != nil {
			return models.ContentIntent{}, err
		}
		op, err := uuid.NewV7()
		if err != nil {
			return models.ContentIntent{}, err
		}
		at := timestamppb.Now()
		cmd.Metadata = &common.CommandMetadata{Actor: &common.ActorContext{SessionId: l.SessionID, SubjectId: l.Actor.ID}, IssuedAt: at, CommandId: cid.String(), OperationId: op.String(), CorrelationId: op.String(), SchemaVersion: 1}
		entity, stream := cid, "screening_session"
		if cmd.GetPublishSurvey() != nil {
			stream = "questionnaire_version"
		} else if x := cmd.GetStart(); x != nil {
			x.DisclaimerAcceptedAt = at
		} else {
			entity, err = uuid.Parse(id)
			if err != nil {
				return models.ContentIntent{}, err
			}
		}
		meta := delivery.Metadata{ID: cid, OperationID: op, EntityID: entity, Version: int64(version) + 1, Kind: delivery.Command, Stream: stream}
		header, err := json.Marshal(meta)
		if err != nil {
			return models.ContentIntent{}, err
		}
		data, err := proto.Marshal(cmd)
		return models.ContentIntent{CommandID: cid.String(), OperationID: op.String(), Topic: topic, Key: meta.Key(), Header: header, Payload: data}, err
	})
	if err != nil {
		return receipt, err
	}
	receipt = models.OperationKey{Actor: l.Actor.ID, Owner: "screening", ID: intent.OperationID}
	if intent.Acknowledged {
		return receipt, nil
	}
	r := &kgo.Record{Topic: topic, Key: []byte(intent.Key), Value: intent.Payload}
	r.Headers = []kgo.RecordHeader{{Key: delivery.Header, Value: intent.Header}, {Key: "mis-screening-signature", Value: signature(c.key, r, intent.Header)}}
	if err = c.producer.ProduceSync(ctx, r).FirstErr(); err != nil {
		return receipt, unavailable()
	}
	if err = c.journal.AcknowledgeContentIntent(l.Actor.ID, key, fp); err != nil {
		return receipt, unavailable()
	}
	return receipt, nil
}
