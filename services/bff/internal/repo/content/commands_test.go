package content_test

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"os"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/google/uuid"
	"github.com/twmb/franz-go/pkg/kerr"
	"github.com/twmb/franz-go/pkg/kgo"
	"google.golang.org/protobuf/proto"
	"portal/bff/internal/testpg"

	common "portal/bff/internal/gen/commonv1"
	pb "portal/bff/internal/gen/contentcommandsv1"
	events "portal/bff/internal/gen/contenteventsv1"
	c "portal/bff/internal/gen/contentv1"
	"portal/bff/internal/models"
	"portal/bff/internal/repo/archive"
	"portal/bff/internal/repo/content"
	"portal/bff/pkg/delivery"
)

type broker struct {
	mu      sync.Mutex
	records []*kgo.Record
	err     error
}

func (b *broker) ProduceSync(ctx context.Context, records ...*kgo.Record) kgo.ProduceResults {
	b.mu.Lock()
	defer b.mu.Unlock()
	var results kgo.ProduceResults
	for _, record := range records {
		b.records = append(b.records, record)
		results = append(results, kgo.ProduceResult{Record: record, Err: b.err})
	}
	return results
}

var testCommandKey = []byte("0123456789abcdef0123456789abcdef")

func actor() content.Actor {
	return content.Actor{SubjectID: uuid.Must(uuid.NewV7()).String(), SessionID: uuid.Must(uuid.NewV7()).String()}
}
func create() *pb.ContentCommand {
	return &pb.ContentCommand{Payload: &pb.ContentCommand_Create{Create: &pb.CreateArticle{Content: &c.ArticleBody{
		Slug: "go-wire-material", EditorialCode: "GO_WIRE_MATERIAL", SourceVersion: "1.0", Kind: c.MaterialKind_MATERIAL_KIND_ARTICLE,
		Section: "diseases", Title: "Go → Python", Summary: "wire", BodyMarkdown: "Согласованный транспорт",
		Sources: []*c.Source{{Title: "Source", Url: "https://example.org/source"}},
	}}}}
}
func require(t *testing.T, err error) {
	t.Helper()
	if err != nil {
		t.Fatal(err)
	}
}

func TestMain(m *testing.M) { os.Exit(testpg.Main(m.Run)) }

func storedIntent(t *testing.T, store *archive.Store, subject, key string) (models.ContentIntent, int) {
	t.Helper()
	var data []byte
	var intent models.ContentIntent
	require(t, store.QueryRow("SELECT intent FROM content_command_intents WHERE actor_id=$1 AND request_key=$2", subject, key).Scan(&data))
	require(t, json.Unmarshal(data, &intent))
	return intent, len(data)
}

func TestSenderRequiresCommandAuthenticationKey(t *testing.T) {
	store, err := archive.Open(testpg.DSN(t))
	require(t, err)
	defer store.Close()
	for _, key := range [][]byte{nil, {}, make([]byte, 31), make([]byte, 33)} {
		if _, err := content.NewSender(store, &broker{}, "dev.content.commands.v1", key); err == nil {
			t.Fatal("sender accepted missing or invalid command authentication key")
		}
	}
}

func TestAcknowledgedIntentCompactsPayloadAndReplaysReceipt(t *testing.T) {
	path := testpg.DSN(t)
	store, err := archive.Open(path)
	require(t, err)
	b := &broker{}
	sender, err := content.NewSender(store, b, "dev.content.commands.v1", testCommandKey)
	require(t, err)
	a, key := actor(), uuid.NewString()
	cmd := create()
	materialID := uuid.Must(uuid.NewV7()).String()
	cmd.GetCreate().MaterialId = &materialID
	cmd.GetCreate().Content.BodyMarkdown = strings.Repeat("x", 900_000)
	receipt, err := sender.Submit(context.Background(), a, key, "knowledge_article", cmd)
	require(t, err)
	if receipt.MaterialID != materialID {
		t.Fatal("receipt lost the preallocated material identity")
	}
	saved, size := storedIntent(t, store, a.SubjectID, key)
	if len(saved.Payload) != 0 || size > 1024 {
		t.Fatalf("acknowledged command retained %d payload bytes in a %d-byte journal entry", len(saved.Payload), size)
	}
	if saved.CommandID != receipt.CommandID || saved.OperationID != receipt.OperationID {
		t.Fatal("compaction lost receipt identity")
	}
	require(t, store.Close())
	store, err = archive.Open(path)
	require(t, err)
	defer store.Close()
	b.err = errors.New("broker unavailable after acknowledgement")
	sender, err = content.NewSender(store, b, "dev.content.commands.v2", testCommandKey)
	require(t, err)
	a.SessionID = uuid.Must(uuid.NewV7()).String()
	replayed, err := sender.Submit(context.Background(), a, key, "knowledge_article", cmd)
	require(t, err)
	if replayed != receipt || len(b.records) != 1 {
		t.Fatal("receipt replay changed identity or republished an acknowledged command")
	}
	cmd.GetCreate().Content.Title = "Changed after acknowledgement"
	_, err = sender.Submit(context.Background(), a, key, "knowledge_article", cmd)
	var problem *models.Problem
	if !errors.As(err, &problem) || problem.Code != "IDEMPOTENCY_KEY_REUSED" || len(b.records) != 1 {
		t.Fatalf("compact receipt lost payload conflict detection: %v", err)
	}
}

func TestBanRejectsNewIntentButReplaysAnAcknowledgedReceipt(t *testing.T) {
	store, err := archive.Open(testpg.DSN(t))
	require(t, err)
	defer store.Close()
	b := &broker{}
	sender, err := content.NewSender(store, b, "dev.content.commands.v1", testCommandKey)
	require(t, err)
	a, key := actor(), uuid.NewString()
	receipt, err := sender.Submit(context.Background(), a, key, "knowledge_article", create())
	require(t, err)
	deny := func() error { return models.Fail(models.Forbidden, "PUBLICATION_BANNED") }
	replay, err := sender.SubmitChecked(context.Background(), a, key, "knowledge_article", create(), deny)
	require(t, err)
	if replay != receipt || len(b.records) != 1 {
		t.Fatal("ban changed an acknowledged receipt")
	}
	_, err = sender.SubmitChecked(context.Background(), a, uuid.NewString(), "knowledge_article", create(), deny)
	var problem *models.Problem
	if !errors.As(err, &problem) || problem.Code != "PUBLICATION_BANNED" || len(b.records) != 1 {
		t.Fatalf("banned author submitted a new command: %v", err)
	}
}

type failingAcknowledgementJournal struct{ *archive.Store }

func (j failingAcknowledgementJournal) AcknowledgeContentIntent(string, string, [32]byte) error {
	return errors.New("simulated journal acknowledgement failure")
}

func TestJournalAcknowledgementFailureRetainsOriginalCommandForRetry(t *testing.T) {
	store, err := archive.Open(testpg.DSN(t))
	require(t, err)
	defer store.Close()
	b := &broker{}
	sender, err := content.NewSender(failingAcknowledgementJournal{store}, b, "dev.content.commands.v1", testCommandKey)
	require(t, err)
	a, key := actor(), uuid.NewString()
	receipt, err := sender.Submit(context.Background(), a, key, "knowledge_article", create())
	if !errors.Is(err, content.ErrUnavailable) || receipt != (content.Receipt{}) {
		t.Fatalf("journal failure returned receipt %+v and error %v", receipt, err)
	}
	saved, _ := storedIntent(t, store, a.SubjectID, key)
	if len(b.records) != 1 || !bytes.Equal(saved.Payload, b.records[0].Value) {
		t.Fatal("failed journal acknowledgement discarded the retry payload")
	}
	sender, err = content.NewSender(store, b, "dev.content.commands.v1", testCommandKey)
	require(t, err)
	receipt, err = sender.Submit(context.Background(), a, key, "knowledge_article", create())
	require(t, err)
	if len(b.records) != 2 || !bytes.Equal(b.records[0].Value, b.records[1].Value) ||
		receipt.CommandID != saved.CommandID || receipt.OperationID != saved.OperationID {
		t.Fatal("retry after journal failure changed the command identity")
	}
	saved, _ = storedIntent(t, store, a.SubjectID, key)
	if len(saved.Payload) != 0 {
		t.Fatal("successful retry did not compact the journal")
	}
}

func TestUncertainAckAndRestartPreserveOriginalCommandAndSession(t *testing.T) {
	path := testpg.DSN(t)
	store, err := archive.Open(path)
	require(t, err)
	b := &broker{err: errors.New("simulated uncertain broker ack")}
	sender, err := content.NewSender(store, b, "dev.content.commands.v1", testCommandKey)
	require(t, err)
	a, key := actor(), uuid.NewString()
	r, err := sender.Submit(context.Background(), a, key, "knowledge_article", create())
	if !errors.Is(err, content.ErrUnavailable) || r.OperationID != "" {
		t.Fatal("no receipt before broker ack")
	}
	// An entry written by the previous version has no acknowledgement marker.
	_, err = store.Exec("UPDATE content_command_intents SET intent=intent-'Acknowledged' WHERE actor_id=$1 AND request_key=$2", a.SubjectID, key)
	require(t, err)
	require(t, store.Close())
	store, err = archive.Open(path)
	require(t, err)
	defer store.Close()
	b.err = nil
	sender, err = content.NewSender(store, b, "dev.content.commands.v1", testCommandKey)
	require(t, err)
	a.SessionID = uuid.Must(uuid.NewV7()).String()
	r, err = sender.Submit(context.Background(), a, key, "knowledge_article", create())
	require(t, err)
	if len(b.records) != 2 || !bytes.Equal(b.records[0].Value, b.records[1].Value) || !bytes.Equal(b.records[0].Headers[0].Value, b.records[1].Headers[0].Value) {
		t.Fatal("retry changed wire command")
	}
	var decoded pb.ContentCommand
	require(t, proto.Unmarshal(b.records[1].Value, &decoded))
	if r.OperationID != decoded.Metadata.OperationId || decoded.Metadata.Actor.SessionId == a.SessionID {
		t.Fatal("receipt/session identity changed")
	}
}

func TestPersistedIntentUsesCurrentTopicAfterRestart(t *testing.T) {
	path := testpg.DSN(t)
	store, err := archive.Open(path)
	require(t, err)
	b := &broker{err: errors.New("simulated uncertain broker ack")}
	sender, err := content.NewSender(store, b, "dev.content.commands.v1", testCommandKey)
	require(t, err)
	a, key := actor(), uuid.NewString()
	_, err = sender.Submit(context.Background(), a, key, "knowledge_article", create())
	if !errors.Is(err, content.ErrUnavailable) {
		t.Fatalf("expected uncertain ack, got %v", err)
	}
	require(t, store.Close())
	store, err = archive.Open(path)
	require(t, err)
	defer store.Close()
	const currentTopic = "dev.content.commands.v2"
	sender, err = content.NewSender(store, b, currentTopic, testCommandKey)
	require(t, err)
	a.SessionID = uuid.Must(uuid.NewV7()).String()
	receipt, err := sender.Submit(context.Background(), a, key, "knowledge_article", create())
	if !errors.Is(err, content.ErrUnavailable) || receipt != (content.Receipt{}) {
		t.Fatalf("retry returned receipt %+v before broker ack: %v", receipt, err)
	}
	b.err = nil
	receipt, err = sender.Submit(context.Background(), a, key, "knowledge_article", create())
	require(t, err)
	if len(b.records) != 3 || b.records[0].Topic != "dev.content.commands.v1" {
		t.Fatal("expected original attempt and two retries")
	}
	for _, record := range b.records[1:] {
		if record.Topic != currentTopic {
			t.Fatalf("retry sent to obsolete topic %q, want %q", record.Topic, currentTopic)
		}
		if !bytes.Equal(record.Key, b.records[0].Key) || !bytes.Equal(record.Value, b.records[0].Value) ||
			len(record.Headers) != 2 || record.Headers[0].Key != delivery.Header || record.Headers[1].Key != content.CommandSignatureHeader ||
			!bytes.Equal(record.Headers[0].Value, b.records[0].Headers[0].Value) {
			t.Fatal("topic change altered the original command or delivery identity")
		}
	}
	var original pb.ContentCommand
	require(t, proto.Unmarshal(b.records[0].Value, &original))
	if receipt.CommandID != original.Metadata.CommandId || receipt.OperationID != original.Metadata.OperationId ||
		receipt.MaterialID != original.Metadata.CommandId || original.Metadata.Actor.SessionId == a.SessionID {
		t.Fatal("topic change altered receipt or session identity")
	}
	changed := create()
	changed.GetCreate().Content.Title = "Changed after topic migration"
	_, err = sender.Submit(context.Background(), a, key, "knowledge_article", changed)
	var problem *models.Problem
	if !errors.As(err, &problem) || problem.Kind != models.Conflict || problem.Code != "IDEMPOTENCY_KEY_REUSED" || len(b.records) != 3 {
		t.Fatalf("topic change allowed idempotency key reuse: %v", err)
	}
}

func TestOversizedCommandDoesNotReserveIdempotencyKey(t *testing.T) {
	store, err := archive.Open(testpg.DSN(t))
	require(t, err)
	defer store.Close()
	b := &broker{}
	sender, err := content.NewSender(store, b, "dev.content.commands.v1", testCommandKey)
	require(t, err)

	a, key := actor(), uuid.NewString()
	cmd := create()
	cmd.GetCreate().Content.BodyMarkdown = strings.Repeat("x", 999_600)
	if proto.Size(cmd) >= content.CommandBatchMaxBytes {
		t.Fatal("test command must exceed the limit only after adding delivery metadata")
	}
	receipt, err := sender.Submit(context.Background(), a, key, "knowledge_article", cmd)
	var problem *models.Problem
	if !errors.As(err, &problem) || problem.Kind != models.Invalid || problem.Code != "VALIDATION_ERROR" || receipt != (content.Receipt{}) {
		t.Fatalf("oversized command returned receipt %+v and error %v", receipt, err)
	}
	if len(b.records) != 0 {
		t.Fatal("oversized command reached Kafka")
	}
	_, err = sender.Submit(context.Background(), a, key, "knowledge_article", create())
	require(t, err)
}

func TestArticleBodyLimitReservesCapacityForPublishedEvents(t *testing.T) {
	for _, entityType := range []string{"knowledge_article", "doctor_route"} {
		for _, action := range []string{"create", "update"} {
			for _, extra := range []int{0, 1} {
				name := entityType + "/" + action
				if extra == 0 {
					name += "/at_limit"
				} else {
					name += "/over_limit"
				}
				t.Run(name, func(t *testing.T) {
					store, err := archive.Open(testpg.DSN(t))
					require(t, err)
					defer store.Close()
					b := &broker{}
					sender, err := content.NewSender(store, b, "dev.content.commands.v1", testCommandKey)
					require(t, err)
					cmd := create()
					body := cmd.GetCreate().Content
					if entityType == "doctor_route" {
						body.Kind, body.Section = c.MaterialKind_MATERIAL_KIND_DOCTOR_ROUTE, ""
					}
					// 4 KiB below the Kafka batch limit, measured as Protobuf bytes.
					body.BodyMarkdown = strings.Repeat("x", 995_916)
					overhead := proto.Size(body) - len(body.BodyMarkdown)
					body.BodyMarkdown = strings.Repeat("x", 995_916-overhead+extra)
					if action == "update" {
						cmd.Payload = &pb.ContentCommand_Update{Update: &pb.UpdateArticle{
							ExpectedArticle: &c.ArticleReference{ArticleId: uuid.Must(uuid.NewV7()).String(), Version: (1 << 63) - 2},
							Content:         body,
						}}
					}
					a, key := actor(), uuid.NewString()
					receipt, err := sender.Submit(context.Background(), a, key, entityType, cmd)
					if extra == 0 {
						require(t, err)
						if receipt.OperationID == "" || len(b.records) != 1 {
							t.Fatal("body at the safe limit was not delivered")
						}
						return
					}
					var problem *models.Problem
					if !errors.As(err, &problem) || problem.Kind != models.Invalid || problem.Code != "VALIDATION_ERROR" || receipt != (content.Receipt{}) {
						t.Fatalf("unsafe body returned receipt %+v and error %v", receipt, err)
					}
					if len(b.records) != 0 {
						t.Fatal("unsafe body reached Kafka")
					}
					body.BodyMarkdown = "corrected"
					_, err = sender.Submit(context.Background(), a, key, entityType, cmd)
					require(t, err)
				})
			}
		}
	}
}

func TestBrokerSizeRejectionIsNonRetryable(t *testing.T) {
	store, err := archive.Open(testpg.DSN(t))
	require(t, err)
	defer store.Close()
	for _, brokerErr := range []*kerr.Error{kerr.MessageTooLarge, kerr.RecordListTooLarge} {
		t.Run(brokerErr.Message, func(t *testing.T) {
			b := &broker{err: brokerErr}
			sender, err := content.NewSender(store, b, "dev.content.commands.v1", testCommandKey)
			require(t, err)
			receipt, err := sender.Submit(context.Background(), actor(), uuid.NewString(), "knowledge_article", create())
			var problem *models.Problem
			if !errors.As(err, &problem) || problem.Kind != models.Invalid || problem.Code != "VALIDATION_ERROR" || receipt != (content.Receipt{}) {
				t.Fatalf("broker rejection returned receipt %+v and error %v", receipt, err)
			}
		})
	}
}

func TestSameKeyWithDifferentPayloadConflicts(t *testing.T) {
	store, err := archive.Open(testpg.DSN(t))
	require(t, err)
	defer store.Close()
	b := &broker{}
	sender, err := content.NewSender(store, b, "dev.content.commands.v1", testCommandKey)
	require(t, err)
	a, key := actor(), uuid.NewString()
	cmd := create()
	_, err = sender.Submit(context.Background(), a, key, "knowledge_article", cmd)
	require(t, err)
	cmd.GetCreate().Content.Title = "Changed"
	if _, err = sender.Submit(context.Background(), a, key, "knowledge_article", cmd); err == nil {
		t.Fatal("key reuse was accepted")
	}
	if len(b.records) != 1 {
		t.Fatal("conflict reached broker")
	}
}

func TestInputMetadataCannotClaimAnotherActor(t *testing.T) {
	store, err := archive.Open(testpg.DSN(t))
	require(t, err)
	defer store.Close()
	b := &broker{}
	sender, err := content.NewSender(store, b, "dev.content.commands.v1", testCommandKey)
	require(t, err)
	cmd := create()
	cmd.Metadata = &common.CommandMetadata{Actor: &common.ActorContext{SubjectId: "browser claim"}}
	if _, err = sender.Submit(context.Background(), actor(), uuid.NewString(), "knowledge_article", cmd); err == nil {
		t.Fatal("untrusted metadata accepted")
	}
	if len(b.records) != 0 {
		t.Fatal("untrusted identity published")
	}
}

func TestConcurrentRetryUsesOneIntent(t *testing.T) {
	store, err := archive.Open(testpg.DSN(t))
	require(t, err)
	defer store.Close()
	b := &broker{}
	sender, err := content.NewSender(store, b, "dev.content.commands.v1", testCommandKey)
	require(t, err)
	a, key := actor(), uuid.NewString()
	var group sync.WaitGroup
	var receipts [2]content.Receipt
	for i := range 2 {
		group.Go(func() {
			receipt, err := sender.Submit(context.Background(), a, key, "knowledge_article", create())
			if err != nil {
				t.Error(err)
			}
			receipts[i] = receipt
		})
	}
	group.Wait()
	if receipts[0] == (content.Receipt{}) || receipts[0] != receipts[1] {
		t.Fatal("concurrent retries returned different receipts")
	}
	// The second caller may observe the first caller's persisted acknowledgement.
	if len(b.records) < 1 || len(b.records) > 2 ||
		(len(b.records) == 2 && !bytes.Equal(b.records[0].Value, b.records[1].Value)) {
		t.Fatal("concurrent retries generated different intents")
	}
}

func TestEmitInteroperabilityRecord(t *testing.T) {
	output := os.Getenv("MIS34_WIRE_OUTPUT")
	if output == "" {
		t.Skip("run Content transport integration")
	}
	store, err := archive.Open(testpg.DSN(t))
	require(t, err)
	defer store.Close()
	a := content.Actor{SubjectID: os.Getenv("MIS34_SUBJECT_ID"), SessionID: os.Getenv("MIS34_SESSION_ID")}
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	client, err := kgo.NewClient(kgo.SeedBrokers(os.Getenv("TEST_KAFKA_BROKERS")), kgo.AllowAutoTopicCreation())
	require(t, err)
	defer client.Close()
	commandKey, err := content.ReadCommandKey(os.Getenv("MIS34_COMMAND_KEY_FILE"))
	require(t, err)
	sender, err := content.NewSender(store, client, os.Getenv("MIS34_COMMAND_TOPIC"), commandKey)
	require(t, err)
	r, err := sender.Submit(ctx, a, uuid.NewString(), "knowledge_article", create())
	require(t, err)
	encoded, err := json.Marshal(r)
	require(t, err)
	require(t, os.WriteFile(output, encoded, 0600))
}

func TestConsumePythonEvents(t *testing.T) {
	topic := os.Getenv("MIS34_EVENT_TOPIC")
	if topic == "" {
		t.Skip("run Content transport integration")
	}
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
	defer cancel()
	client, err := kgo.NewClient(kgo.SeedBrokers(os.Getenv("TEST_KAFKA_BROKERS")), kgo.ConsumeTopics(topic),
		kgo.ConsumerGroup("mis34-go-events-"+uuid.NewString()), kgo.ConsumeResetOffset(kgo.NewOffset().AtStart()))
	require(t, err)
	defer client.Close()
	var versions []uint64
	seen := map[string]bool{}
	for len(versions) < 6 {
		fetches := client.PollRecords(ctx, 6)
		require(t, fetches.Err())
		iter := fetches.RecordIter()
		for !iter.Done() {
			r := iter.Next()
			var event events.ContentEvent
			require(t, proto.Unmarshal(r.Value, &event))
			if event.Metadata.EntityId != os.Getenv("MIS34_EVENT_ENTITY") {
				continue
			}
			if len(r.Headers) != 1 || r.Headers[0].Key != delivery.Header {
				t.Fatal("missing MIS-29 header")
			}
			var header delivery.Metadata
			require(t, json.Unmarshal(r.Headers[0].Value, &header))
			if header.ID.String() != event.Metadata.EventId || header.Version != int64(event.Metadata.EntityVersion) ||
				header.Key() != string(r.Key) || header.Kind != delivery.Event {
				t.Fatal("header does not match ContentEvent")
			}
			if len(versions) == 1 && !seen[event.Metadata.EventId] {
				t.Fatal("retry changed event ID")
			}
			seen[event.Metadata.EventId] = true
			versions = append(versions, event.Metadata.EntityVersion)
		}
	}
	want := []uint64{1, 1, 2, 3, 4, 5}
	for i, version := range versions {
		if version != want[i] {
			t.Fatal("unexpected version order", versions)
		}
	}
}
