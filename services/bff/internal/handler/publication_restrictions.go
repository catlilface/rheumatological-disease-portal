package handler

import (
	"context"
	"portal/bff/internal/models"
)

func (a *API) publicationRestrictions() {
	a.on("setPublicationRestriction", administrator, bind(func(c *call, x struct {
		Active bool
		Reason string
	}) (any, error) {
		c.header.Set("Cache-Control", "no-store")
		port, ok := a.auth.(interface {
			SetPublicationRestriction(context.Context, string, string, string, bool, string) (models.PublicationRestriction, error)
		})
		if !ok {
			return nil, models.Fail(models.Unavailable, "DIRECTORY_UNAVAILABLE")
		}
		return port.SetPublicationRestriction(c.ctx, c.accessCookie, c.id(idempotencyHeader), c.id("author_id"), x.Active, x.Reason)
	}))
}
