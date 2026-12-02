package handler

import (
	"encoding/json"
	"os"
	"portal/bff/internal/models"
	"portal/bff/internal/repo/reports"
	"portal/bff/internal/service"
	wire "portal/reportwire"
	"time"
)

func reportOperation(c *call) bool {
	return c.id("owner") == service.OwnerReporting || c.id("owner") == service.OwnerFiles
}
func remoteResource(c *call, id string) bool {
	return id == opGetReport || id == opDownloadOwnPdf || id == opGetOperation && (c.id("owner") == "content" || reportOperation(c))
}

// All resource queries below use Documents' protected reads. Never fall back to
// the demo implementation if a production dependency is missing.
func (a *API) ReportDocuments(s service.Reports, remote *reports.Client) {
	a.reportDocs = remote
	missing := func() error { return models.Fail(models.Unavailable, "REPORTS_UNAVAILABLE") }
	a.on(opRequestPdf, current, bind(func(c *call, x models.ReportRequest) (any, error) {
		if remote == nil {
			return nil, missing()
		}
		if c.actor.Kind != "guest" {
			if e := c.actor.RequirePatient(); e != nil {
				return nil, e
			}
		}
		at := time.Now().UTC()
		if !at.Before(c.validUntil) {
			return nil, models.Fail(models.Unavailable, "AUTHORIZATION_UNAVAILABLE")
		}
		data, e := a.reportSelection(c, x)
		if e != nil {
			return nil, e
		}
		spec, e := json.Marshal(x)
		if e != nil {
			return nil, e
		}
		if c.ctx.Err() != nil || !time.Now().Before(c.validUntil) {
			return nil, models.Fail(models.Unavailable, "AUTHORIZATION_UNAVAILABLE")
		}
		cmd := wire.Command{At: at, Action: wire.Create, Doctor: x.Kind == models.DoctorReport, Spec: spec, Lines: data}
		if x.Result != nil {
			cmd.Result = x.Result.ID
			cmd.Version = uint64(x.Result.Version)
		}
		return c.receipt(remote.Send(c.ctx, c.login, c.id(idempotencyHeader), c.fingerprint, cmd))
	}))
	a.on(opGetReport, current, func(c *call) (any, error) {
		if remote == nil {
			return nil, missing()
		}
		r, e := remote.Report(c.ctx, c.login, c.id("report_id"))
		if e != nil {
			return nil, e
		}
		return struct {
			models.Report
			URL string `json:"download_url"`
		}{r, apiBase + "/reports/" + r.ID + "/pdf"}, nil
	})
	a.on(opDownloadOwnPdf, current, func(c *call) (any, error) {
		if remote == nil {
			return nil, missing()
		}
		if c.actor.Kind == models.MemberActor && !c.actor.Consent {
			return nil, c.actor.RequirePatient()
		}
		id := c.id("report_id")
		data, e := remote.PDF(c.ctx, c.login, id)
		return pdf{"report-" + id + ".pdf", data}, e
	})
	for _, id := range []string{opIssueDoctorLink, opRevokeDoctorLink} {
		a.on(id, member, func(c *call) (any, error) {
			if remote == nil {
				return nil, missing()
			}
			origin := os.Getenv("REPORT_PUBLIC_ORIGIN")
			if origin == "" {
				origin = c.origin
			}
			return c.receipt(remote.Send(c.ctx, c.login, c.id(idempotencyHeader), c.fingerprint, wire.Command{Doctor: true, Origin: origin, Action: id, Report: c.id("report_id"), Share: c.id("share_id")}))
		})
	}
	a.on(opGetDoctorLink, member, func(c *call) (any, error) {
		if remote == nil {
			return nil, missing()
		}
		return remote.Share(c.ctx, c.login, c.id("report_id"), c.id("share_id"))
	})
	a.on(opRedeemDoctorLink, public, bind(func(c *call, x struct{ Token string }) (any, error) {
		if remote == nil {
			return nil, missing()
		}
		r, e := remote.Redeem(c.ctx, x.Token)
		if e != nil {
			return nil, e
		}
		return pdf{"report-" + r.ID + ".pdf", r.PDF}, nil
	}))
}
