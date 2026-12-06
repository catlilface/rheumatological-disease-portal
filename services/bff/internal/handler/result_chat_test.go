package handler

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/google/uuid"
	"golang.org/x/net/websocket"
	"google.golang.org/grpc"
	"google.golang.org/grpc/metadata"
	"portal/bff/cmd/config"
	ai "portal/bff/internal/gen/aiv1"
	"portal/bff/internal/handler/middleware"
	"portal/bff/internal/models"
)

type chatIdentity struct{ Identity }

func (chatIdentity) Session(_ context.Context, cookie string) (*models.Login, error) {
	if cookie == "" {
		return nil, models.Fail(models.Unauthenticated, "SESSION_REQUIRED")
	}
	kind := models.MemberActor
	if cookie == "guest" {
		kind = models.GuestActor
	}
	return &models.Login{Actor: &models.Actor{Kind: kind, ID: "trusted-owner", Consent: cookie == "patient"}, SessionID: "trusted-session", Access: cookie}, nil
}

type chatRPC struct {
	ai.AiServiceClient
	request  chan *ai.ChatRequest
	release  chan struct{}
	finished chan struct{}
}

func (s *chatRPC) StreamChat(ctx context.Context, r *ai.ChatRequest, _ ...grpc.CallOption) (grpc.ServerStreamingClient[ai.ChatEvent], error) {
	md, _ := metadata.FromOutgoingContext(ctx)
	if len(md.Get("authorization")) != 1 || md.Get("authorization")[0] != "Bearer patient" {
		panic("missing private credential")
	}
	s.request <- r
	return &chatStream{ctx: ctx, release: s.release, finished: s.finished}, nil
}

type chatStream struct {
	grpc.ClientStream
	ctx      context.Context
	index    int
	release  chan struct{}
	finished chan struct{}
}

func (s *chatStream) Recv() (*ai.ChatEvent, error) {
	s.index++
	switch s.index {
	case 1:
		return &ai.ChatEvent{Payload: &ai.ChatEvent_Thinking{Thinking: "reason"}}, nil
	case 2:
		select {
		case <-s.release:
		case <-s.ctx.Done():
			close(s.finished)
			return nil, s.ctx.Err()
		}
		return &ai.ChatEvent{Payload: &ai.ChatEvent_Delta{Delta: "part"}}, nil
	case 3:
		return &ai.ChatEvent{Payload: &ai.ChatEvent_Completed{Completed: &ai.ChatResponse{Revision: 1, Answer: "full"}}}, nil
	default:
		return nil, io.EOF
	}
}
func chatTestServer(t *testing.T, configure ...func(*ChatSources)) (*httptest.Server, *chatRPC, string) {
	t.Helper()
	cfg := config.Settings{Hosts: []string{"*"}}
	spec, err := loadContract(os.DirFS("../../../../contracts/http"))
	if err != nil {
		t.Fatal(err)
	}
	mux := http.NewServeMux()
	a := &API{mux: mux, cfg: cfg, auth: chatIdentity{}, pending: spec}
	rpc := &chatRPC{request: make(chan *ai.ChatRequest, 1), release: make(chan struct{}), finished: make(chan struct{})}
	ref := models.ResultRef{ID: uuid.Must(uuid.NewV7()).String(), Version: 2}
	sources := ChatSources{Exact: func(_ context.Context, l *models.Login, r models.ResultRef) (models.Result, error) {
		if r != ref || l.Actor.ID != "trusted-owner" {
			return models.Result{}, models.NotFound()
		}
		return models.Result{ResultRef: r, ScreeningID: "private-screening", Risk: "low", SurveyMeta: models.SurveyMeta{WeightsVersion: "draft-v1"}}, nil
	}, Cabinet: func(_ context.Context, l *models.Login) (json.RawMessage, error) {
		if l.Actor.ID != "trusted-owner" {
			t.Error("unexpected cabinet owner")
		}
		return json.RawMessage(`{"medications":["demo"]}`), nil
	}, History: func(_ context.Context, l *models.Login, w models.Window) (models.Page[models.Result], error) {
		if l.Actor.ID != "trusted-owner" {
			t.Error("unexpected history owner")
		}
		return models.Page[models.Result]{}, nil
	}}
	for _, f := range configure {
		f(&sources)
	}
	a.ResultChat(rpc, sources)
	server := httptest.NewServer(middleware.Browser(mux, cfg, apiBase))
	t.Cleanup(server.Close)
	return server, rpc, apiBase + "/results/" + ref.ID + "/versions/2/explanation/chat"
}
func TestResultChatRejectsBeforeUpgrade(t *testing.T) {
	server, _, path := chatTestServer(t)
	for _, tc := range []struct {
		cookie, origin, path string
		want                 int
	}{{"patient", "https://elsewhere.invalid", path, 403}, {"patient", "", path, 403}, {"", server.URL, path, 401}, {"guest", server.URL, path, 403}, {"no-consent", server.URL, path, 403}, {"patient", server.URL, apiBase + "/results/" + uuid.Must(uuid.NewV7()).String() + "/versions/2/explanation/chat", 404}} {
		req, _ := http.NewRequest("GET", server.URL+tc.path, nil)
		req.Header.Set("Origin", tc.origin)
		req.Header.Set("Connection", "Upgrade")
		req.Header.Set("Upgrade", "websocket")
		req.AddCookie(&http.Cookie{Name: sessionCookieName, Value: tc.cookie})
		res, err := server.Client().Do(req)
		if err != nil {
			t.Fatal(err)
		}
		res.Body.Close()
		if res.StatusCode != tc.want {
			t.Errorf("expected %d, got %d", tc.want, res.StatusCode)
		}
	}
}
func connectChat(t *testing.T, server *httptest.Server, path string) *websocket.Conn {
	t.Helper()
	cfg, err := websocket.NewConfig("ws"+strings.TrimPrefix(server.URL, "http")+path, server.URL)
	if err != nil {
		t.Fatal(err)
	}
	cfg.Header.Set("Cookie", sessionCookieName+"=patient")
	ws, err := websocket.DialConfig(cfg)
	if err != nil {
		t.Fatal(err)
	}
	t.Cleanup(func() { ws.Close() })
	ws.SetDeadline(time.Now().Add(3 * time.Second))
	return ws
}
func sendChat(t *testing.T, ws *websocket.Conn) {
	t.Helper()
	err := websocket.JSON.Send(ws, map[string]any{"request_id": uuid.Must(uuid.NewV7()).String(), "conversation_id": uuid.Must(uuid.NewV7()).String(), "expected_revision": 0, "message": "Уточните, пожалуйста"})
	if err != nil {
		t.Fatal(err)
	}
}
func TestResultChatFactsFailureIsBoundedAndDoesNotCallAI(t *testing.T) {
	server, rpc, path := chatTestServer(t, func(s *ChatSources) {
		s.Cabinet = func(ctx context.Context, _ *models.Login) (json.RawMessage, error) {
			if deadline, ok := ctx.Deadline(); !ok || time.Until(deadline) > 4*time.Second {
				t.Error("unbounded cabinet read")
			}
			return nil, errors.New("SENSITIVE backend detail")
		}
	})
	ws := connectChat(t, server, path)
	sendChat(t, ws)
	var frame chatFrame
	if err := websocket.JSON.Receive(ws, &frame); err != nil || frame.Type != "error" || strings.Contains(frame.Text, "SENSITIVE") {
		t.Fatal(err, frame)
	}
	select {
	case <-rpc.request:
		t.Fatal("partial facts reached AI")
	default:
	}
}

func TestResultChatStreamsOwnerSnapshotAndCancelsOnDisconnect(t *testing.T) {
	for _, disconnect := range []bool{false, true} {
		server, rpc, path := chatTestServer(t)
		ws := connectChat(t, server, path)
		sendChat(t, ws)
		var frame chatFrame
		if err := websocket.JSON.Receive(ws, &frame); err != nil || frame.Type != "thinking" || frame.Text != "reason" {
			t.Fatal(err, frame)
		}
		req := <-rpc.request
		if req.Context.Actor.SubjectId != "trusted-owner" || req.Context.Actor.SessionId != "trusted-session" || req.Snapshot.OwnerSubjectId != "trusted-owner" || req.Snapshot.Version != 2 || req.Snapshot.Result.Fields["risk_level"].GetStringValue() != "low" || strings.Contains(req.Snapshot.Result.String(), "private-screening") {
			t.Fatal("incorrect snapshot or identity")
		}
		if facts := req.GetPatientFacts(); facts.GetFields()["cabinet"].GetStructValue().GetFields()["medications"].GetListValue().GetValues()[0].GetStringValue() != "demo" || facts.GetFields()["previous_results"].GetListValue() == nil {
			t.Fatal("missing patient facts")
		}
		if disconnect {
			ws.Close()
			select {
			case <-rpc.finished:
			case <-time.After(2 * time.Second):
				t.Fatal("generation still running after disconnect")
			}
			continue
		}
		close(rpc.release)
		for _, want := range []string{"delta", "completed"} {
			if err := websocket.JSON.Receive(ws, &frame); err != nil || frame.Type != want {
				t.Fatal(err, frame)
			}
		}
		if frame.Text != "full" || frame.Revision == nil || *frame.Revision != 1 {
			t.Fatal(frame)
		}
	}
}
