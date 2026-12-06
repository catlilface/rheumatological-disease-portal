package handler

import (
	"context"
	"encoding/json"
	"net/http"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/google/uuid"
	"golang.org/x/net/websocket"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"
	"google.golang.org/protobuf/encoding/protojson"
	"google.golang.org/protobuf/types/known/structpb"
	ai "portal/bff/internal/gen/aiv1"
	common "portal/bff/internal/gen/commonv1"
	"portal/bff/internal/models"
)

type chatTurn struct {
	ConversationID   string  `json:"conversation_id"`
	RequestID        string  `json:"request_id"`
	ExpectedRevision *uint64 `json:"expected_revision"`
	Message          string  `json:"message"`
}

func uuid7(id string) bool {
	u, err := uuid.Parse(id)
	return err == nil && u.Version() == 7 && u.Variant() == uuid.RFC4122 && id == u.String()
}
func (t chatTurn) valid() bool {
	return uuid7(t.ConversationID) && uuid7(t.RequestID) && t.ExpectedRevision != nil && strings.TrimSpace(t.Message) != "" && utf8.RuneCountInString(t.Message) <= 8000
}

type chatFrame struct {
	Type          string  `json:"type"`
	Text          string  `json:"text"`
	Revision      *uint64 `json:"revision,omitempty"`
	SafetyRefusal bool    `json:"safety_refusal,omitempty"`
}

// Select only facts pinned to this result version. In particular, never substitute
// the current (possibly edited) screening session for an early red-flag result.
func chatSnapshot(owner string, r models.Result) (*ai.Snapshot, error) {
	object := func(fields map[string]any) (*structpb.Struct, error) {
		raw, err := json.Marshal(fields)
		if err != nil {
			return nil, err
		}
		var s structpb.Struct
		err = protojson.Unmarshal(raw, &s)
		return &s, err
	}
	q, err := object(map[string]any{
		"survey_id": r.SurveyID, "weights_version": r.WeightsVersion,
		"contributing_answers": r.Contributions,
	})
	if err != nil {
		return nil, err
	}
	result, err := object(map[string]any{
		"risk_level": r.Risk, "score": r.Score, "scoring_complete": r.Complete, "block_scores": r.Blocks,
		"red_flag": r.RedFlag, "red_flag_codes": r.Flags, "recommendations": r.Recommendations,
		"thresholds_status": r.ThresholdsStatus, "disclaimer": r.Disclaimer,
	})
	if err != nil {
		return nil, err
	}
	return &ai.Snapshot{OwnerSubjectId: owner, ResultId: r.ID, Version: uint64(r.Version), Questionnaire: q, Result: result}, nil
}

// A turn gets a fresh browser cookie and an owner-checked, immutable snapshot. A
// reconnect can replay the same request without keeping conversation state in BFF.
func (a *API) ResultChat(client ai.AiServiceClient, sources ChatSources) {
	const id = "streamResultChat"
	e := a.pending[id]
	delete(a.pending, id)
	a.mux.HandleFunc(e.pattern, func(w http.ResponseWriter, r *http.Request) {
		if !a.trustedOrigin(r) {
			problem(w, models.Fail(models.Forbidden, "BROWSER_REQUEST_DENIED"))
			return
		}
		c, err := a.prepare(w, r, e)
		if err != nil {
			problem(w, err)
			return
		}
		if r.ProtoMajor != 1 || !strings.EqualFold(r.Header.Get("Upgrade"), "websocket") {
			w.Header().Set("Upgrade", "websocket")
			w.WriteHeader(http.StatusUpgradeRequired)
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), 4*time.Second)
		defer cancel()
		var login *models.Login
		var result models.Result
		prepareTurn := func() {
			var session *models.Login
			session, err = a.auth.Session(ctx, c.accessCookie)
			if err != nil {
				return
			}
			if err = session.Actor.RequirePatient(); err != nil {
				return
			}
			if client == nil {
				err = models.Fail(models.Unavailable, "AI_UNAVAILABLE")
				return
			}
			// Demo sessions can rotate in-place once the transaction is released.
			actor := *session.Actor
			login = &models.Login{Actor: &actor, SessionID: session.SessionID, Access: session.Access}
			result, err = sources.Exact(ctx, login, c.result())
		}
		if a.demo {
			a.tx.Within(prepareTurn)
		} else {
			prepareTurn()
		}
		if err != nil {
			problem(w, err)
			return
		}
		snap, err := chatSnapshot(login.Actor.ID, result)
		if err != nil {
			problem(w, err)
			return
		}
		cancel()
		websocket.Handler(func(ws *websocket.Conn) {
			proxyChat(ws, client, login, snap, func(ctx context.Context) (*structpb.Struct, error) {
				var facts *structpb.Struct
				var loadErr error
				if !a.demo {
					return sources.patientFacts(ctx, login, result)
				}
				a.tx.Within(func() {
					// Production private owners re-check this credential independently.
					session, err := a.auth.Session(ctx, c.accessCookie)
					if err != nil {
						loadErr = err
						return
					}
					if session.Actor.ID != login.Actor.ID || session.SessionID != login.SessionID {
						loadErr = models.NotFound()
						return
					}
					facts, loadErr = sources.patientFacts(ctx, session, result)
				})
				return facts, loadErr
			})
		}).ServeHTTP(w, r)
	})
}

func proxyChat(ws *websocket.Conn, client ai.AiServiceClient, l *models.Login, snap *ai.Snapshot, loadFacts func(context.Context) (*structpb.Struct, error)) {
	defer ws.Close()
	send := func(f chatFrame) error {
		ws.SetWriteDeadline(time.Now().Add(5 * time.Second))
		return websocket.JSON.Send(ws, f)
	}
	ws.MaxPayloadBytes = 64 << 10
	ws.SetReadDeadline(time.Now().Add(10 * time.Second))
	var t chatTurn
	if err := websocket.JSON.Receive(ws, &t); err != nil || !t.valid() {
		_ = send(chatFrame{Type: "error", Text: "Некорректное сообщение."})
		return
	}
	// Clear deadlines inherited from net/http after the upgrade. The AI service
	// enforces its own configured deadline (up to five minutes) on every RPC.
	ws.SetReadDeadline(time.Time{})
	ctx, cancel := context.WithTimeout(ws.Request().Context(), 5*time.Minute)
	defer cancel()
	go func() { // Closing the widget must cancel even while the provider is silent.
		var extra string
		_ = websocket.Message.Receive(ws, &extra)
		cancel()
	}()
	factsCtx, stop := context.WithTimeout(ctx, 4*time.Second)
	facts, err := loadFacts(factsCtx)
	stop()
	if err != nil {
		_ = send(chatFrame{Type: "error", Text: "Не удалось загрузить данные для пояснения. Проверьте доступ и попробуйте ещё раз."})
		return
	}
	ctx = metadata.AppendToOutgoingContext(ctx, "authorization", "Bearer "+l.Access)
	req := &ai.ChatRequest{
		Context:        &common.RequestContext{RequestId: t.RequestID, Actor: &common.ActorContext{SubjectId: l.Actor.ID, SessionId: l.SessionID}},
		ConversationId: t.ConversationID, ExpectedRevision: *t.ExpectedRevision,
		Message: t.Message, Snapshot: snap, PatientFacts: facts,
	}
	stream, err := client.StreamChat(ctx, req)
	for err == nil {
		var event *ai.ChatEvent
		event, err = stream.Recv()
		if err != nil {
			break
		}
		var f chatFrame
		switch p := event.Payload.(type) {
		case *ai.ChatEvent_State:
			f.Type, f.Text = "state", p.State
		case *ai.ChatEvent_Thinking:
			f.Type, f.Text = "thinking", p.Thinking
		case *ai.ChatEvent_Delta:
			f.Type, f.Text = "delta", p.Delta
		case *ai.ChatEvent_Completed:
			f.Type, f.Text, f.Revision = "completed", p.Completed.Answer, &p.Completed.Revision
			f.SafetyRefusal = p.Completed.SafetyRefusal
			if p.Completed.OffTopic {
				f.Type = "rejected"
			}
			_ = send(f)
			return
		default:
			continue
		}
		if send(f) != nil {
			return
		}
	}
	text := "Не удалось получить ответ ИИ. Попробуйте ещё раз."
	switch status.Code(err) {
	case codes.Unauthenticated, codes.PermissionDenied:
		text = "Нет доступа к пояснению. Проверьте вход в аккаунт и согласие на обработку данных."
	case codes.FailedPrecondition:
		text = "Сервис ИИ сейчас недоступен."
	case codes.Aborted:
		text = "Диалог изменился. Обновите страницу результата, чтобы начать новый чат."
	}
	_ = send(chatFrame{Type: "error", Text: text})
}
