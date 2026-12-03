package handler

import (
	"slices"

	"portal/bff/internal/models"
	"portal/bff/internal/repo/screening"
	"portal/bff/internal/service"
)

func (c *call) owned(param string) service.OwnedID {
	return service.OwnedID{Owner: c.actor.ID, ID: c.id(param)}
}

func (c *call) result() models.ResultRef {
	return models.ResultRef{ID: c.id("result_id"), Version: c.version()}
}

// These endpoints do no local read-modify-write work; never hold the BFF store lock over an RPC.
func screeningEndpoint(id string) bool {
	switch id {
	case opStartScreening, opSaveAnswer, "continueAfterRedFlag", "completeScreening", "abandonScreening", opGetScreening, opGetLatestResult, opGetExactResult, opListScreeningResults:
		return true
	}
	return false
}

func (a *API) SurveyPublication(client *screening.Client) {
	a.on("publishSurvey", current, func(c *call) (any, error) {
		if !slices.Contains(c.login.Roles, "admin") {
			return nil, models.Fail(models.Forbidden, "ADMIN_REQUIRED")
		}
		return c.receipt(client.Send(c.ctx, c.login, c.id(idempotencyHeader), "publishSurvey", "", c.body))
	})
}

// RemoteScreening is the sole production transport for Screening data.
func (a *API) RemoteScreening(client *screening.Client) {
	a.remoteScreening = client
	a.on(opListScreeningResults, member, func(c *call) (any, error) { return client.History(c.ctx, c.login, c.window) })
	a.on(opGetSurvey, public, func(c *call) (any, error) {
		return client.Survey(c.ctx, c.id("survey_id"), c.optional("weights_version"))
	})
	a.on(opGetScreening, current, func(c *call) (any, error) { return client.Session(c.ctx, c.login, c.id("screening_id")) })
	a.on(opGetLatestResult, current, func(c *call) (any, error) { return client.Latest(c.ctx, c.login, c.id("screening_id")) })
	a.on(opGetExactResult, current, func(c *call) (any, error) { return client.Exact(c.ctx, c.login, c.result()) })
	for _, id := range []string{opStartScreening, opSaveAnswer, "continueAfterRedFlag", "completeScreening", "abandonScreening"} {
		a.on(id, current, func(c *call) (any, error) {
			return c.receipt(client.Send(c.ctx, c.login, c.id(idempotencyHeader), id, c.id("screening_id"), c.body))
		})
	}
}

func (a *API) Screening(s Screenings) {
	a.on(opListScreeningResults, member, func(c *call) (any, error) { return s.History(c.actor.ID, c.window) })
	a.on(opGetSurvey, public, func(c *call) (any, error) { return s.Survey(c.id("survey_id"), c.optional("weights_version")) })
	command(a, opStartScreening, current, service.OwnerScreening, func(c *call, x service.Start) ([]models.Resource, error) { return s.Start(c.actor.ID, x) })
	a.on(opGetScreening, current, func(c *call) (any, error) { return s.Get(c.owned("screening_id")) })
	command(a, opSaveAnswer, current, service.OwnerScreening, func(c *call, x service.Answer) ([]models.Resource, error) {
		return s.Answer(c.owned("screening_id"), x)
	})
	revisions := map[string]func(service.OwnedID, service.Revision) ([]models.Resource, error){
		"continueAfterRedFlag": s.Continue,
		"completeScreening":    s.Complete,
		"abandonScreening":     s.Abandon,
	}
	for id, apply := range revisions {
		command(a, id, current, service.OwnerScreening, func(c *call, x service.Revision) ([]models.Resource, error) {
			return apply(c.owned("screening_id"), x)
		})
	}
	a.on(opGetLatestResult, current, func(c *call) (any, error) { return s.Latest(c.owned("screening_id")) })
	a.on(opGetExactResult, current, func(c *call) (any, error) { return s.Exact(c.actor.ID, c.result()) })
}

func (a *API) Explanations(s Screenings) {
	source := func(c *call) (models.Result, error) {
		if a.demo {
			return s.Exact(c.actor.ID, c.result())
		}
		if c.exactResult == nil || c.exactResult.ResultRef != c.result() {
			return models.Result{}, models.NotFound()
		}
		return *c.exactResult, nil
	}
	command(a, opRequestExplanation, current, service.OwnerAI, func(c *call, _ empty) ([]models.Resource, error) {
		r, err := source(c)
		if err != nil {
			return nil, err
		}
		return s.Explain(c.actor.ID, r)
	})
	a.on(opGetExplanation, current, func(c *call) (any, error) {
		r, err := source(c)
		if err != nil {
			return nil, err
		}
		return s.Explanation(c.actor.ID, r.ResultRef)
	})
}
