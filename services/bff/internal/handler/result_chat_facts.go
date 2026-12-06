package handler

import (
	"bytes"
	"context"
	"encoding/json"

	"google.golang.org/protobuf/encoding/protojson"
	"google.golang.org/protobuf/types/known/structpb"
	"portal/bff/internal/models"
)

// Each source reads as the authenticated login, never an owner from the browser.
type ChatSources struct {
	Exact   func(context.Context, *models.Login, models.ResultRef) (models.Result, error)
	Cabinet func(context.Context, *models.Login) (json.RawMessage, error)
	History func(context.Context, *models.Login, models.Window) (models.Page[models.Result], error)
}

const (
	chatPageSize       = 100
	maxChatHistoryRows = 10000
	maxChatFactsBytes  = 1 << 20
)

func (s ChatSources) patientFacts(ctx context.Context, login *models.Login, current models.Result) (*structpb.Struct, error) {
	unavailable := models.Fail(models.Unavailable, "CHAT_FACTS_UNAVAILABLE")
	cabinet, err := s.Cabinet(ctx, login)
	if err != nil {
		return nil, err
	}
	if len(cabinet) > maxChatFactsBytes || !bytes.HasPrefix(bytes.TrimSpace(cabinet), []byte("{")) || !json.Valid(cabinet) {
		return nil, unavailable
	}
	previous := []map[string]any{}
	seen := map[string]bool{}
	for offset := 0; ; {
		if err := ctx.Err(); err != nil {
			return nil, err
		}
		page, err := s.History(ctx, login, models.Window{Limit: chatPageSize, Offset: offset})
		if err != nil {
			return nil, err
		}
		n := len(page.Items)
		if page.Total > maxChatHistoryRows || n > chatPageSize || offset+n > page.Total || n == 0 && offset < page.Total {
			return nil, unavailable
		}
		for _, r := range page.Items {
			// Owner history is sorted by UUIDv7 result ID, then revision, newest first.
			// One questionnaire contributes its latest outcome; the selected screening
			// (including later revisions) belongs exclusively to the pinned snapshot.
			if r.ID >= current.ID || r.ScreeningID == current.ScreeningID || seen[r.ID] {
				continue
			}
			seen[r.ID] = true
			row := map[string]any{"score": r.Score, "scoring_complete": r.Complete, "red_flag": r.RedFlag}
			switch r.Risk {
			case "low", "medium", "high", "red_flag":
				row["risk_level"] = r.Risk
			}
			switch r.ThresholdsStatus {
			case "approved", "draft":
				row["thresholds_status"] = r.ThresholdsStatus
			}
			previous = append(previous, row)
		}
		offset += n
		if offset == page.Total {
			break
		}
	}
	raw, err := json.Marshal(map[string]any{"cabinet": cabinet, "previous_results": previous})
	if err != nil || len(raw) > maxChatFactsBytes {
		return nil, unavailable
	}
	var facts structpb.Struct
	if err := protojson.Unmarshal(raw, &facts); err != nil {
		return nil, unavailable
	}
	return &facts, ctx.Err()
}
