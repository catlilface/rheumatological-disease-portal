package handler

import (
	"context"
	"portal/bff/internal/models"
	"slices"
)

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
	a.siteRoutes(editor)
	a.on("listAccounts", administrator, func(c *call) (any, error) {
		c.header.Set("Cache-Control", "no-store")
		directory, ok := a.auth.(interface {
			Accounts(context.Context, string, string, string, models.Window) (any, error)
		})
		if !ok {
			return nil, models.Fail(models.Unavailable, "DIRECTORY_UNAVAILABLE")
		}
		return directory.Accounts(c.ctx, c.accessCookie, c.id("email"), c.id("role"), c.window)
	})
	a.on("listAuthorContent", administrator, func(c *call) (any, error) {
		c.header.Set("Cache-Control", "no-store")
		if editor == nil {
			return nil, contentUnavailable()
		}
		return editor.AuthorContent(c.ctx, c.login, c.id("author_id"), c.window, models.AuthorContentFilter{})
	})
	a.on("listMyMaterials", current, func(c *call) (any, error) {
		c.header.Set("Cache-Control", "no-store")
		if !slices.Equal(c.login.Roles, []string{"editor"}) {
			return nil, models.Fail(models.Forbidden, "EDITORIAL_ROLE_REQUIRED")
		}
		if editor == nil {
			return nil, contentUnavailable()
		}
		return editor.AuthorContent(c.ctx, c.login, c.actor.ID, c.window, models.AuthorContentFilter{EditorialOnly: true, Status: c.optional("status")})
	})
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
		Reason          string             `json:"reason"`
	}
	for id, action := range map[string]string{"createMaterial": "create", "updateMaterial": "update", "submitMaterial": "submit", "approveMaterial": "approve", "publishMaterial": "publish", "unpublishMaterial": "unpublish", "deleteMaterial": "delete", "rejectMaterial": "reject"} {
		a.on(id, current, bind(func(c *call, x input) (any, error) {
			c.header.Set("Cache-Control", "no-store")
			if editor == nil {
				return nil, contentUnavailable()
			}
			return c.receipt(editor.Send(c.ctx, c.login, c.id(idempotencyHeader), action, c.id("material_id"), x.ExpectedVersion, x.Content, x.Reason))
		}))
	}
}
