package handler

import "portal/bff/internal/models"

func (a *API) Content(content Publications) {
	a.on(opGetArticle, public, func(c *call) (any, error) { return content.Article(c.id("slug")) })
	a.on(opGetDoctorRoute, public, func(c *call) (any, error) { return content.DoctorRoute(), nil })
	a.on(opListArticles, public, func(c *call) (any, error) {
		return content.List(c.optional("disease_tag"), c.optional("section"), c.window), nil
	})
}

func contentUnavailable() error { return models.Fail(models.Unavailable, "CONTENT_UNAVAILABLE") }
func (a *API) RemoteContent(reader ContentReader) {
	a.on(opGetArticle, public, func(c *call) (any, error) {
		c.header.Set("Cache-Control", "no-store")
		if reader == nil {
			return nil, contentUnavailable()
		}
		return reader.ReadArticle(c.ctx, c.id("slug"))
	})
	a.on(opGetDoctorRoute, public, func(c *call) (any, error) {
		c.header.Set("Cache-Control", "no-store")
		if reader == nil {
			return nil, contentUnavailable()
		}
		return reader.ReadDoctorRoute(c.ctx)
	})
	a.on(opListArticles, public, func(c *call) (any, error) {
		c.header.Set("Cache-Control", "no-store")
		if reader == nil {
			return nil, contentUnavailable()
		}
		return reader.ReadList(c.ctx, c.optional("disease_tag"), c.optional("section"), c.window)
	})
}

func (a *API) Editorial(editor ContentEditor) {
	a.editorial = editor
	a.on("listReviewQueue", current, func(c *call) (any, error) {
		c.header.Set("Cache-Control", "no-store")
		if editor == nil {
			return nil, contentUnavailable()
		}
		return editor.ReviewQueue(c.ctx, c.login, c.window)
	})
	a.on("getCurrentMaterial", current, func(c *call) (any, error) {
		c.header.Set("Cache-Control", "no-store")
		if editor == nil {
			return nil, contentUnavailable()
		}
		return editor.Current(c.ctx, c.login, c.id("material_id"))
	})
	a.on("getMaterialVersion", current, func(c *call) (any, error) {
		c.header.Set("Cache-Control", "no-store")
		if editor == nil {
			return nil, contentUnavailable()
		}
		return editor.Revision(c.ctx, c.login, c.id("material_id"), c.version())
	})
	type input struct {
		ExpectedVersion int                `json:"expected_version"`
		Content         models.ContentBody `json:"content"`
	}
	for id, action := range map[string]string{"createMaterial": "create", "updateMaterial": "update", "submitMaterial": "submit", "approveMaterial": "approve", "publishMaterial": "publish", "unpublishMaterial": "unpublish", "deleteMaterial": "delete"} {
		a.on(id, current, bind(func(c *call, x input) (any, error) {
			c.header.Set("Cache-Control", "no-store")
			if editor == nil {
				return nil, contentUnavailable()
			}
			return c.receipt(editor.Send(c.ctx, c.login, c.id(idempotencyHeader), action, c.id("material_id"), x.ExpectedVersion, x.Content))
		}))
	}
}
