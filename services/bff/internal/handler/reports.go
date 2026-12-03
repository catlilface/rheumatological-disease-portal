package handler

import (
	"portal/bff/internal/models"
	"portal/bff/internal/service"
)

type resultLookup func(string, models.ResultRef) (models.Result, error)

func (f resultLookup) Exact(owner string, ref models.ResultRef) (models.Result, error) {
	return f(owner, ref)
}

func (a *API) Reports(s service.Reports) {
	a.reports = s
	a.on(opRequestPdf, current, bind(func(c *call, x models.ReportRequest) (any, error) {
		if err := s.AuthorizeCreate(c.actor, x); err != nil {
			return nil, err
		}
		reports := s
		if !a.demo {
			reports.Results = resultLookup(func(_ string, ref models.ResultRef) (models.Result, error) {
				return a.remoteScreening.Exact(c.ctx, c.login, ref)
			})
		}
		return a.accept(c, service.OwnerReporting, func() ([]models.Resource, error) { return reports.Create(c.actor, x) })
	}))
	a.on(opGetReport, current, func(c *call) (any, error) {
		r, err := s.Get(c.actor, c.id("report_id"))
		if err != nil {
			return nil, err
		}
		return struct {
			models.Report
			URL string `json:"download_url"`
		}{r, apiBase + "/reports/" + r.ID + "/pdf"}, nil
	})
	file := func(r models.Report) pdf { return pdf{"report-" + r.ID + ".pdf", r.PDF} }
	a.on(opDownloadOwnPdf, current, func(c *call) (any, error) {
		r, err := s.Get(c.actor, c.id("report_id"))
		if err != nil {
			return nil, err
		}
		return file(r), nil
	})
	command(a, opIssueDoctorLink, member, service.OwnerFiles, func(c *call, _ empty) ([]models.Resource, error) {
		return s.Issue(c.actor, c.id("report_id"), c.origin)
	})
	a.on(opGetDoctorLink, member, func(c *call) (any, error) { return s.Share(c.actor, c.id("report_id"), c.id("share_id")) })
	command(a, opRevokeDoctorLink, member, service.OwnerFiles, func(c *call, _ empty) ([]models.Resource, error) {
		return s.Revoke(c.actor, c.id("report_id"), c.id("share_id"))
	})
	a.on(opRedeemDoctorLink, public, bind(func(c *call, x struct{ Token string }) (any, error) {
		r, err := s.Redeem(x.Token)
		if err != nil {
			return nil, err
		}
		return file(r), nil
	}))
}
