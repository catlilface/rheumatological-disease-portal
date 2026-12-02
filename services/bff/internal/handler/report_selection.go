package handler

import (
	pb "portal/bff/internal/gen/cabinetv1"
	"portal/bff/internal/models"
	"portal/bff/internal/service"
)

// Read exact, currently authorized sources while the browser session is present.
// The async worker receives a frozen selection, never an access cookie.
func (a *API) reportSelection(c *call, x models.ReportRequest) ([]string, error) {
	var r *models.Result
	if x.Result != nil {
		if c.exactResult != nil && c.exactResult.ResultRef == *x.Result {
			r = c.exactResult
		} else {
			v, e := a.remoteScreening.Exact(c.ctx, c.login, *x.Result)
			if e != nil {
				return nil, e
			}
			r = &v
		}
	}
	var records service.ReportRecords
	if x.Kind == models.DoctorReport {
		if err := c.actor.RequirePatient(); err != nil {
			return nil, err
		}
		if a.cabinet == nil {
			return nil, models.Fail(models.Unavailable, "CABINET_UNAVAILABLE")
		}
		raw, e := a.cabinet.Read(c.ctx, c.login, &pb.CabinetQuery{Action: "doctorSnapshot", FromDate: x.From, ToDate: x.To, Sections: x.Sections})
		if e != nil {
			return nil, e
		}
		records, e = service.DecodeReportRecords(raw, x.Sections)
		if e != nil {
			return nil, e
		}
	}
	return service.SelectedReportLines(x, r, records)
}
