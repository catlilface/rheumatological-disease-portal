package models

import (
	"cmp"
	"slices"
	"time"
)

type ReportCourse struct {
	Medication string     `json:"medication_id"`
	Regimen    Regimen    `json:"regimen"`
	From       time.Time  `json:"effective_from"`
	Until      *time.Time `json:"effective_until,omitempty"`
	Timezone   string     `json:"timezone"`
}

// One read of one owner's aggregate. Never silently truncate a doctor report
// to the first patient-UI page or fill an unrequested section.
func (c Cabinet) DoctorSnapshot(p Period, sections []string, now time.Time) (map[string]any, error) {
	tz := c.location()
	from, e := time.ParseInLocation(time.DateOnly, p.From, tz)
	to, e2 := time.ParseInLocation(time.DateOnly, p.To, tz)
	if e != nil || e2 != nil || to.Before(from) || to.After(from.AddDate(1, 0, 0)) || len(sections) == 0 || len(sections) > 3 {
		return nil, Fail(Invalid, "INVALID_DATE_RANGE")
	}
	out := map[string]any{}
	const maxRows = 10000
	w := Window{Limit: maxRows}
	for _, s := range sections {
		if _, exists := out[s]; exists {
			return nil, Fail(Invalid, "VALIDATION_ERROR")
		}
		switch s {
		case "diary":
			page, e := c.Entries(p, w)
			if e != nil {
				return nil, e
			}
			if page.Total > maxRows {
				return nil, Fail(Invalid, "SNAPSHOT_TOO_LARGE")
			}
			out[s] = page.Items
		case "intakes":
			page, e := c.Doses(p, "", "", w, now)
			if e != nil {
				return nil, e
			}
			if page.Total > maxRows {
				return nil, Fail(Invalid, "SNAPSHOT_TOO_LARGE")
			}
			out[s] = page.Items
		case "medications":
			rows := []ReportCourse{}
			for _, r := range c.courses {
				if !r.From.Before(to.AddDate(0, 0, 1)) || (!r.Until.IsZero() && !r.Until.After(from)) || r.Regimen.Starts > p.To || (r.Regimen.Ends != "" && r.Regimen.Ends < p.From) {
					continue
				}
				course := ReportCourse{Medication: r.Medication, Regimen: r.Regimen, From: r.From, Timezone: r.Timezone}
				if !r.Until.IsZero() {
					end := r.Until
					course.Until = &end
				}
				rows = append(rows, course)
			}
			if len(rows) > maxRows {
				return nil, Fail(Invalid, "SNAPSHOT_TOO_LARGE")
			}
			slices.SortFunc(rows, func(a, b ReportCourse) int {
				return cmp.Or(a.From.Compare(b.From), cmp.Compare(a.Medication, b.Medication))
			})
			out[s] = rows
		default:
			return nil, Fail(Invalid, "VALIDATION_ERROR")
		}
	}
	return out, nil
}
