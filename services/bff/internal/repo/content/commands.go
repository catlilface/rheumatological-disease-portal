// Package content contains transport adapters; the Content service owns outcomes.
package content

import (
	"context"
	"crypto/sha256"
	"encoding/json"
	"errors"
	"time"

	"github.com/google/uuid"
	"github.com/twmb/franz-go/pkg/kerr"
	"github.com/twmb/franz-go/pkg/kgo"
	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/types/known/timestamppb"

	common "portal/bff/internal/gen/commonv1"
	pb "portal/bff/internal/gen/contentcommandsv1"
	c "portal/bff/internal/gen/contentv1"
	"portal/bff/internal/models"
	"portal/bff/pkg/delivery"
)

type Actor struct{ SubjectID, SessionID string }
type Receipt struct {
	CommandID   string `json:"command_id"`
	OperationID string `json:"operation_id"`
	MaterialID  string `json:"material_id"`
}
type IntentJournal interface {
	FindContentIntent(string, string) (models.ContentIntent, bool, error)
	PrepareContentIntent(string, string, [32]byte, func() (models.ContentIntent, error)) (models.ContentIntent, error)
	AcknowledgeContentIntent(string, string, [32]byte) error
}

// ReservedEntity returns a saved route; it never validates or acknowledges a retry.
func (s *Sender) ReservedEntity(actor, key string) (string, bool, error) {
	i, found, err := s.journal.FindContentIntent(actor, key)
	if err != nil || !found {
		return "", false, err
	}
	var envelope delivery.Metadata
	if err := json.Unmarshal(i.Header, &envelope); err != nil {
		return "", false, err
	}
	return envelope.Stream, true, nil
}

type Sender struct {
	journal    IntentJournal
	broker     delivery.Broker
	topic      string
	commandKey [32]byte
}

var ErrUnavailable = errors.New("content command delivery unavailable")

// CommandBatchMaxBytes is the batch limit enforced by the Content producer.
const CommandBatchMaxBytes = 1_000_012

// Match Content's normalized body limit. Leave 4 KiB for the full published
// Article snapshot, event metadata, delivery header and Kafka record framing.
const articleBodyMaxBytes = CommandBatchMaxBytes - 4*1024

// Reserve enough space for the Kafka batch and single-record framing.
const commandFramingBytes = 128

func NewSender(journal IntentJournal, broker delivery.Broker, topic string, commandKey []byte) (*Sender, error) {
	if journal == nil || broker == nil || !delivery.ValidTopic(topic) || len(commandKey) != 32 {
		return nil, errors.New("invalid Content sender configuration")
	}
	sender := &Sender{journal: journal, broker: broker, topic: topic}
	copy(sender.commandKey[:], commandKey)
	return sender, nil
}
func validID(value string) bool {
	id, err := uuid.Parse(value)
	return err == nil && id.Version() == 7 && id.String() == value
}

func (s *Sender) Submit(ctx context.Context, actor Actor, key, entityType string, input *pb.ContentCommand) (Receipt, error) {
	return s.SubmitChecked(ctx, actor, key, entityType, input, nil)
}

// Check new intents inside the journal reservation; existing receipts stay replayable.
func (s *Sender) SubmitChecked(ctx context.Context, actor Actor, key, entityType string, input *pb.ContentCommand, check func() error) (Receipt, error) {
	invalid := func() (Receipt, error) { return Receipt{}, models.Fail(models.Invalid, "VALIDATION_ERROR") }
	id, err := uuid.Parse(key)
	if err != nil || id == uuid.Nil || !validID(actor.SubjectID) || !validID(actor.SessionID) || input == nil || input.Metadata != nil ||
		(entityType != "knowledge_article" && entityType != "doctor_route" && entityType != "community" && entityType != "site_settings") || (entityType == "community") != (input.GetCommunity() != nil) || (entityType == "site_settings") != (input.GetSiteChange() != nil) {
		return invalid()
	}
	if proto.Size(input) > CommandBatchMaxBytes {
		return invalid()
	}
	command := proto.Clone(input).(*pb.ContentCommand)
	var reference *c.ArticleReference
	var body *c.ArticleBody
	switch payload := command.Payload.(type) {
	case *pb.ContentCommand_SiteChange:
		// The metadata references an already staged public file; no file bytes go on Kafka.
	case *pb.ContentCommand_Community:
		// The owner validates the moderation target; the record key is the command ID.
	case *pb.ContentCommand_Create:
		if payload.Create == nil || payload.Create.Content == nil {
			return invalid()
		}
		body = payload.Create.Content
		kind := payload.Create.Content.Kind
		if kind == c.MaterialKind_MATERIAL_KIND_UNSPECIFIED {
			kind = c.MaterialKind_MATERIAL_KIND_ARTICLE
		}
		if (entityType == "doctor_route" && kind != c.MaterialKind_MATERIAL_KIND_DOCTOR_ROUTE) ||
			(entityType == "knowledge_article" && kind != c.MaterialKind_MATERIAL_KIND_ARTICLE) {
			return invalid()
		}
		if payload.Create.MaterialId != nil && !validID(payload.Create.GetMaterialId()) {
			return invalid()
		}
	case *pb.ContentCommand_Update:
		reference = payload.Update.GetExpectedArticle()
		body = payload.Update.GetContent()
	case *pb.ContentCommand_SubmitForReview:
		reference = payload.SubmitForReview.GetExpectedArticle()
	case *pb.ContentCommand_Approve:
		reference = payload.Approve.GetExpectedArticle()
	case *pb.ContentCommand_Reject:
		reference = payload.Reject.GetExpectedArticle()
	case *pb.ContentCommand_Publish:
		reference = payload.Publish.GetExpectedArticle()
	case *pb.ContentCommand_Unpublish:
		reference = payload.Unpublish.GetExpectedArticle()
	case *pb.ContentCommand_Delete:
		reference = payload.Delete.GetExpectedArticle()
	default:
		return invalid()
	}
	if proto.Size(body) > articleBodyMaxBytes {
		return invalid()
	}
	if command.GetCreate() == nil && command.GetCommunity() == nil && command.GetSiteChange() == nil && (reference == nil || !validID(reference.ArticleId) || reference.Version < 1 || reference.Version >= (1<<63)-1) {
		return invalid()
	}
	data, err := proto.MarshalOptions{Deterministic: true}.Marshal(command)
	if err != nil {
		return invalid()
	}
	fingerprint := sha256.Sum256(append([]byte(entityType+"\x00"), data...))
	intent, err := s.journal.PrepareContentIntent(actor.SubjectID, key, fingerprint, func() (models.ContentIntent, error) {
		if check != nil {
			if err := check(); err != nil {
				return models.ContentIntent{}, err
			}
		}
		cid, err := uuid.NewV7()
		if err != nil {
			return models.ContentIntent{}, err
		}
		opid, err := uuid.NewV7()
		if err != nil {
			return models.ContentIntent{}, err
		}
		command.Metadata = &common.CommandMetadata{CommandId: cid.String(), OperationId: opid.String(), SchemaVersion: 1,
			Actor: &common.ActorContext{SubjectId: actor.SubjectID, SessionId: actor.SessionID}, IssuedAt: timestamppb.New(time.Now().UTC()), CorrelationId: opid.String()}
		mid, version := cid, int64(1)
		if create := command.GetCreate(); create != nil {
			if create.GetMaterialId() != "" {
				mid = uuid.MustParse(create.GetMaterialId())
			}
		} else if reference != nil {
			mid, version = uuid.MustParse(reference.ArticleId), int64(reference.Version+1)
		}
		header, err := json.Marshal(delivery.Metadata{ID: cid, OperationID: opid, Stream: entityType, EntityID: mid, Version: version, Kind: delivery.Command})
		if err != nil {
			return models.ContentIntent{}, err
		}
		payload, err := proto.MarshalOptions{Deterministic: true}.Marshal(command)
		if err != nil {
			return models.ContentIntent{}, err
		}
		recordKey := entityType + ":" + mid.String()
		if len(recordKey)+len(payload)+len(delivery.Header)+len(header)+len(CommandSignatureHeader)+32+commandFramingBytes > CommandBatchMaxBytes {
			return models.ContentIntent{}, models.Fail(models.Invalid, "VALIDATION_ERROR")
		}
		return models.ContentIntent{CommandID: cid.String(), OperationID: opid.String(), Topic: s.topic, Key: recordKey, Payload: payload, Header: header}, nil
	})
	if err != nil {
		return Receipt{}, err
	}
	var envelope delivery.Metadata
	if err = json.Unmarshal(intent.Header, &envelope); err != nil {
		return Receipt{}, err
	}
	receipt := Receipt{CommandID: intent.CommandID, OperationID: intent.OperationID, MaterialID: envelope.EntityID.String()}
	if intent.Acknowledged {
		return receipt, nil
	}
	// Retain the journaled command identity, but route retries to the current topic.
	record := &kgo.Record{Topic: s.topic, Key: []byte(intent.Key), Value: intent.Payload, Headers: []kgo.RecordHeader{{Key: delivery.Header, Value: intent.Header}}}
	record.Headers = append(record.Headers, kgo.RecordHeader{Key: CommandSignatureHeader,
		Value: commandSignature(s.commandKey[:], record.Topic, record.Key, record.Value, intent.Header)})
	if err = s.broker.ProduceSync(ctx, record).FirstErr(); err != nil {
		if errors.Is(err, kerr.MessageTooLarge) || errors.Is(err, kerr.RecordListTooLarge) {
			return invalid()
		}
		return Receipt{}, ErrUnavailable
	}
	if err = s.journal.AcknowledgeContentIntent(actor.SubjectID, key, fingerprint); err != nil {
		return Receipt{}, ErrUnavailable
	}
	return receipt, nil
}
