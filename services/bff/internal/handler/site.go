package handler

import (
	"net/http"

	"portal/bff/internal/models"
)

func (a *API) siteRoutes(editor ContentEditor) {
	a.on("getSiteSettings", public, func(c *call) (any, error) {
		c.header.Set("Cache-Control", "no-store")
		if editor == nil {
			return nil, contentUnavailable()
		}
		return editor.Site(c.ctx)
	})
	a.on("getSiteLegal", public, func(c *call) (any, error) {
		slug := c.id("slug") // The path parameter is constrained to the shipped document catalog.
		location := "/policy/" + slug + ".pdf"
		if slug != "personal-info-agreement" {
			if editor == nil {
				return nil, contentUnavailable()
			}
			site, e := editor.Site(c.ctx)
			if e != nil {
				return nil, e
			}
			if v, ok := site.Settings[slug]; ok {
				location = apiBase + "/site/files/" + v.ID
			}
		}
		c.header.Set("Cache-Control", "no-store")
		c.header.Set("Location", location)
		c.status = http.StatusTemporaryRedirect
		return nil, nil
	})
	a.on("getSiteFile", public, func(c *call) (any, error) {
		if editor == nil {
			return nil, contentUnavailable()
		}
		field, data, e := editor.SiteFile(c.ctx, c.id("file_id"))
		if e != nil {
			return nil, e
		}
		c.header.Set("Content-Security-Policy", "sandbox; default-src 'none'")
		c.header.Set("X-Content-Type-Options", "nosniff")
		if field == "logo" {
			return sitePNG(data), nil
		}
		return pdf{filename: "document.pdf", data: data}, nil
	})
	a.on("publishSiteSetting", administrator, bind(func(c *call, x models.SiteChange) (any, error) {
		if editor == nil {
			return nil, contentUnavailable()
		}
		return c.receipt(editor.PublishSetting(c.ctx, c.login, c.id(idempotencyHeader), x))
	}))
}
