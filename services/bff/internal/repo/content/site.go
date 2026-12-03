package content

import (
	"bytes"
	"context"
	"errors"
	"image/png"

	pb "portal/bff/internal/gen/contentcommandsv1"
	api "portal/bff/internal/gen/contentgrpcv1"
	"portal/bff/internal/models"
	"portal/bff/internal/service"
)

func (c *Client) Site(ctx context.Context) (models.SiteSettings, error) {
	site := models.SiteSettings{Settings: map[string]models.Setting{}}
	p, e := c.rpc.GetSiteSettings(ctx, &api.SiteRead{})
	if e != nil {
		return site, readError(e)
	}
	for key, item := range p.Settings {
		site.Settings[key] = models.Setting{ID: item.Id, Version: item.Version, Value: item.Value}
	}
	return site, nil
}
func (c *Client) SiteFile(ctx context.Context, id string) (string, []byte, error) {
	p, e := c.rpc.GetSiteFile(ctx, &api.SiteRead{RevisionId: id})
	if e != nil {
		return "", nil, readError(e)
	}
	return p.Field, p.Data, nil
}
func (c *Client) PublishSetting(ctx context.Context, l *service.Login, key string, x models.SiteChange) (service.OperationKey, error) {
	var op service.OperationKey
	bad := models.Fail(models.Invalid, "INVALID_SITE_SETTING")
	if c.Commands == nil {
		return op, unavailable()
	}
	if len(l.Roles) != 1 || l.Roles[0] != "admin" {
		return op, models.Fail(models.Forbidden, "ADMIN_REQUIRED")
	}
	if x.Expected < 0 || len(x.File) > 700*1024 || len(x.Field) > 64 {
		return op, bad
	}
	if x.File != nil {
		if len(x.File) == 0 || x.Value != "" {
			return op, bad
		}
		if x.Field == "logo" {
			cfg, e := png.DecodeConfig(bytes.NewReader(x.File))
			if e != nil || cfg.Width > 2048 || cfg.Height > 2048 {
				return op, bad
			}
			img, e := png.Decode(bytes.NewReader(x.File))
			if e != nil {
				return op, bad
			}
			var out bytes.Buffer
			if png.Encode(&out, img) != nil || out.Len() > 700*1024 {
				return op, bad
			}
			x.File = out.Bytes()
		}
		pctx, rc := private(ctx, l)
		d, e := c.rpc.StageSiteFile(pctx, &api.SiteUpload{Context: rc, Field: x.Field, Data: x.File})
		if e != nil {
			return op, readError(e)
		}
		x.Value = d.Sha256
	}
	receipt, e := c.Commands.Submit(ctx, Actor{SubjectID: l.Actor.ID, SessionID: l.SessionID}, key, "site_settings", &pb.ContentCommand{Payload: &pb.ContentCommand_SiteChange{SiteChange: &pb.SiteChange{Field: x.Field, Value: x.Value, ExpectedVersion: uint64(x.Expected)}}})
	if errors.Is(e, ErrUnavailable) {
		return op, unavailable()
	}
	return service.OperationKey{Actor: l.Actor.ID, Owner: "content", ID: receipt.OperationID}, e
}
