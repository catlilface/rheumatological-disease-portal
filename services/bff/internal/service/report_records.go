package service

import (
	"encoding/json"
	"time"

	"portal/bff/internal/models"
)

// The renderer accepts only this read-only subset of the cabinet. In production
// these records come from one owner- and consent-checked gRPC snapshot.
type ReportRecords interface {
	Entries(models.Period, models.Window) (models.Page[models.DiaryEntry], error)
	Doses(models.Period, string, string, models.Window) (models.Page[models.Dose], error)
	Medications(models.Window) models.Page[models.Medication]
}

type selectedRecords struct {
	Diary   []models.DiaryEntry   `json:"diary"`
	Intakes []models.Dose         `json:"intakes"`
	Courses []models.ReportCourse `json:"medications"`
}

func DecodeReportRecords(raw json.RawMessage, sections []string) (ReportRecords, error) {
	var r selectedRecords
	invalid := models.Fail(models.Unavailable, "CABINET_SNAPSHOT_UNAVAILABLE")
	if json.Unmarshal(raw, &r) != nil {
		return nil, invalid
	}
	for _, s := range sections {
		switch s {
		case "diary":
			if r.Diary == nil {
				return nil, invalid
			}
		case "intakes":
			if r.Intakes == nil {
				return nil, invalid
			}
		case "medications":
			if r.Courses == nil {
				return nil, invalid
			}
		default:
			return nil, invalid
		}
	}
	return &r, nil
}
func (r *selectedRecords) Entries(models.Period, models.Window) (models.Page[models.DiaryEntry], error) {
	return models.Page[models.DiaryEntry]{Items: r.Diary, Total: len(r.Diary)}, nil
}
func (r *selectedRecords) Doses(models.Period, string, string, models.Window) (models.Page[models.Dose], error) {
	return models.Page[models.Dose]{Items: r.Intakes, Total: len(r.Intakes)}, nil
}
func (r *selectedRecords) Medications(models.Window) models.Page[models.Medication] {
	p := models.Page[models.Medication]{Total: len(r.Courses)}
	for _, c := range r.Courses {
		v := c.Regimen
		zone, err := time.LoadLocation(c.Timezone)
		if err != nil {
			zone = time.UTC
		}
		v.Starts = max(v.Starts, c.From.In(zone).Format(time.DateOnly))
		if c.Until != nil {
			until := c.Until.Add(-time.Nanosecond).In(zone).Format(time.DateOnly)
			if v.Ends == "" || v.Ends > until {
				v.Ends = until
			}
		}
		p.Items = append(p.Items, models.Medication{ID: c.Medication, Regimen: v})
	}
	return p
}
