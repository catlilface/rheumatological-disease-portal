package app

import (
	"cmp"
	"context"
	"encoding/json"
	"slices"

	pb "portal/bff/internal/gen/cabinetv1"
	"portal/bff/internal/handler"
	"portal/bff/internal/models"
	"portal/bff/internal/repo"
	"portal/bff/internal/service"
)

type chatScreeningOwner interface {
	Exact(context.Context, *models.Login, models.ResultRef) (models.Result, error)
	History(context.Context, *models.Login, models.Window) (models.Page[models.Result], error)
}

func remoteChatSources(s chatScreeningOwner, cabinet handler.CabinetOwner) handler.ChatSources {
	return handler.ChatSources{Exact: s.Exact, History: s.History, Cabinet: func(ctx context.Context, l *models.Login) (json.RawMessage, error) {
		return cabinet.Read(ctx, l, &pb.CabinetQuery{Action: "aiClinicalFacts"})
	}}
}

// The handler runs demo reads under the same transaction lock as demo mutations.
func demoChatSources(s service.Screening, cabinets service.Cabinets, results repo.Store[service.OwnedResult, models.Result]) handler.ChatSources {
	return handler.ChatSources{
		Exact: func(_ context.Context, l *models.Login, r models.ResultRef) (models.Result, error) {
			return s.Exact(l.Actor.ID, r)
		},
		Cabinet: func(_ context.Context, l *models.Login) (json.RawMessage, error) {
			if err := l.Actor.RequirePatient(); err != nil {
				return nil, err
			}
			var c *models.Cabinet
			if cabinets.Archive != nil {
				var err error
				c, err = cabinets.Archive.Cabinet(l.Actor.ID)
				if err != nil {
					return nil, err
				}
			} else if record, ok := cabinets.Records.Get(l.Actor.ID); ok {
				c = record
			} else {
				c = models.NewCabinet()
			}
			return json.Marshal(c.AIClinicalFacts())
		},
		History: func(_ context.Context, l *models.Login, w models.Window) (models.Page[models.Result], error) {
			if s.Archive != nil {
				return s.History(l.Actor.ID, w)
			}
			var owned []models.Result
			for key, r := range results {
				if key.Owner == l.Actor.ID {
					owned = append(owned, r)
				}
			}
			slices.SortFunc(owned, func(a, b models.Result) int {
				return cmp.Or(cmp.Compare(b.ID, a.ID), cmp.Compare(b.Version, a.Version))
			})
			return models.Paginate(owned, w), nil
		},
	}
}
