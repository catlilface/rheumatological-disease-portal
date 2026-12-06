package handler

import (
	"context"
	"encoding/json"
	"errors"
	"portal/bff/internal/models"
	"strings"
	"testing"
)

func TestPreviousResultsArePagedMinimizedAndSeparateFromCurrent(t *testing.T) {
	score := 17
	current := models.Result{ResultRef: models.ResultRef{ID: "04-selected", Version: 1}, ScreeningID: "selected-session"}
	rows := []models.Result{
		{ResultRef: models.ResultRef{ID: "05-newer"}, ScreeningID: "newer-session"},
		{ResultRef: models.ResultRef{ID: current.ID, Version: 2}, ScreeningID: current.ScreeningID}, current,
		{ResultRef: models.ResultRef{ID: "03-private", Version: 2}, ScreeningID: "private", Risk: "low", Score: &score, Complete: true, ThresholdsStatus: "draft"},
		{ResultRef: models.ResultRef{ID: "03-private", Version: 1}, ScreeningID: "private"},
		{ResultRef: models.ResultRef{ID: "01-private"}, ScreeningID: "private2", Risk: "private", ThresholdsStatus: "private"},
	}
	rows[3].Recommendations = []models.Recommendation{{Text: "private"}}
	login := &models.Login{Actor: &models.Actor{ID: "private-owner"}}
	calls := 0
	sources := ChatSources{Cabinet: func(_ context.Context, l *models.Login) (json.RawMessage, error) {
		if l != login {
			t.Fatal("wrong cabinet login")
		}
		return json.RawMessage(`{"diary":[]}`), nil
	}, History: func(_ context.Context, l *models.Login, w models.Window) (models.Page[models.Result], error) {
		if l != login || w.Offset != calls*2 || w.Limit != chatPageSize {
			t.Fatal("wrong login or page", w)
		}
		calls++
		w.Limit = 2
		return models.Paginate(rows, w), nil
	}}
	facts, err := sources.patientFacts(context.Background(), login, current)
	if err != nil {
		t.Fatal(err)
	}
	history := facts.AsMap()["previous_results"].([]any)
	if len(history) != 2 || calls != 3 || history[0].(map[string]any)["score"] != float64(17) || history[0].(map[string]any)["risk_level"] != "low" || strings.Contains(facts.String(), "private") {
		t.Fatal("unexpected history", facts)
	}
}

func TestPatientFactsFailClosed(t *testing.T) {
	for _, tc := range []struct {
		name       string
		cabinet    string
		page       models.Page[models.Result]
		historyErr error
	}{
		{name: "oversized cabinet", cabinet: strings.Repeat(" ", maxChatFactsBytes+1)}, {name: "non-object", cabinet: "[]"}, {name: "malformed", cabinet: "{"},
		{name: "history unavailable", cabinet: "{}", historyErr: errors.New("private upstream message")},
		{name: "stalled history", cabinet: "{}", page: models.Page[models.Result]{Total: 1}},
		{name: "oversized history", cabinet: "{}", page: models.Page[models.Result]{Total: maxChatHistoryRows + 1}},
	} {
		t.Run(tc.name, func(t *testing.T) {
			sources := ChatSources{Cabinet: func(context.Context, *models.Login) (json.RawMessage, error) { return json.RawMessage(tc.cabinet), nil }, History: func(context.Context, *models.Login, models.Window) (models.Page[models.Result], error) {
				return tc.page, tc.historyErr
			}}
			if facts, err := sources.patientFacts(context.Background(), nil, models.Result{}); err == nil || facts != nil {
				t.Fatal("accepted incomplete facts")
			}
		})
	}
}
