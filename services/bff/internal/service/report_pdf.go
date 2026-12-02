package service

import (
	"fmt"
	"maps"
	"slices"
	"strings"
	"time"
	"unicode"

	"github.com/signintech/gopdf"
	"golang.org/x/image/font/gofont/goregular"
	"portal/bff/internal/models"
)

// Snapshot only the sections requested; never derive advice or reinterpret scores.
func SelectedReportLines(x models.ReportRequest, r *models.Result, cabinet ReportRecords) ([]string, error) {
	lines := []string{"Отчёт"}
	if x.Result != nil {
		if r == nil || *x.Result != r.ResultRef {
			return nil, models.NotFound()
		}
		lines = append(lines, "Результат: "+r.ID, fmt.Sprintf("Версия результата: %d", r.Version), "Версия весов: "+r.WeightsVersion, "Статус порогов: "+r.ThresholdsStatus, "Уровень риска: "+r.Risk)
		lines = append(lines, "Анкета: "+r.SurveyID, "Версия оговорки: "+r.DisclaimerVersion)
		if !r.Complete {
			lines = append(lines, "Подсчёт не завершён")
		}
		if r.RedFlag {
			lines = append(lines, "Отметки тревожных признаков: "+strings.Join(r.Flags, ", "))
		}
		for _, b := range slices.Sorted(maps.Keys(r.Blocks)) {
			lines = append(lines, fmt.Sprintf("Блок %s: %d", b, r.Blocks[b]))
		}
		if r.Score != nil {
			lines = append(lines, fmt.Sprintf("Баллы: %d", *r.Score))
		}
		for _, v := range r.Contributions {
			lines = append(lines, fmt.Sprintf("%s: %s (%d)", v.Label, v.Value, v.Weight))
		}
		for _, v := range r.Recommendations {
			lines = append(lines, v.Text)
		}
		lines = append(lines, r.Disclaimer)
	}
	if x.Kind != "doctor" {
		if x.Result == nil {
			return nil, models.NotFound()
		}
		return lines, nil
	}
	lines = append(lines, "Период: "+x.From+" — "+x.To)
	period := models.Period{From: x.From, To: x.To}
	const limit = 2048
	w := models.Window{Limit: limit + 1}
	tooLarge := models.Fail(models.Invalid, "REPORT_TOO_LARGE")
	for _, section := range x.Sections {
		switch section {
		case "diary":
			page, err := cabinet.Entries(period, w)
			if err != nil {
				return nil, err
			}
			if page.Total > limit {
				return nil, tooLarge
			}
			lines = append(lines, "Дневник")
			for _, e := range page.Items {
				v := e.Data
				lines = append(lines, fmt.Sprintf("%s: боль %d; скованность (мин) %d; припухшие суставы %d; болезненные суставы %d; усталость %d; обострение: %t", v.Date, v.Pain, v.Stiffness, v.Swollen, v.Tender, v.Fatigue, v.Flare))
				if v.Notes != nil {
					lines = append(lines, *v.Notes)
				}
			}
		case "medications":
			lines = append(lines, "Лекарства")
			page := cabinet.Medications(w)
			if page.Total > limit {
				return nil, tooLarge
			}
			for _, m := range page.Items {
				v := m.Regimen
				if v.Starts <= x.To && (v.Ends == "" || v.Ends >= x.From) {
					lines = append(lines, fmt.Sprintf("%s: %s; %s; %s — %s", v.Name, v.Dose, strings.Join(v.Times, ", "), v.Starts, v.Ends))
				}
			}
		case "intakes":
			lines = append(lines, "Приёмы")
			page, err := cabinet.Doses(period, "", "", w)
			if err != nil {
				return nil, err
			}
			if page.Total > limit {
				return nil, tooLarge
			}
			for _, v := range page.Items {
				lines = append(lines, v.Scheduled.Format(time.RFC3339)+"; "+v.Medication+"; "+v.Status)
				if v.Note != nil {
					lines = append(lines, *v.Note)
				}
			}
		default:
			return nil, models.Fail(models.Invalid, "INVALID_SECTION")
		}
	}
	return lines, nil
}

func renderPDF(lines []string) ([]byte, error) {
	var p gopdf.GoPdf
	p.Start(gopdf.Config{PageSize: *gopdf.PageSizeA4})
	if err := p.AddTTFFontData("Go", goregular.TTF); err != nil {
		return nil, err
	}
	if err := p.SetFont("Go", "", 11); err != nil {
		return nil, err
	}
	y := 810.
	size := 0
	for _, text := range lines {
		size += len(text)
		if size > 256<<10 {
			return nil, models.Fail(models.Invalid, "REPORT_TOO_LARGE")
		}
		clean := strings.Map(func(r rune) rune {
			if unicode.IsControl(r) {
				return ' '
			}
			return r
		}, text)
		if clean == "" {
			continue
		}
		rows, err := p.SplitText(clean, 500)
		if err != nil {
			return nil, err
		}
		for _, row := range rows {
			if y > 797 {
				p.AddPage()
				y = 48
			}
			p.SetXY(44, y)
			if err := p.Text(row); err != nil {
				return nil, err
			}
			y += 15
		}
	}
	return p.GetBytesPdfReturnErr()
}
