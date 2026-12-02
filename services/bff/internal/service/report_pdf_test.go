package service

import (
	"bytes"
	"strings"
	"testing"

	"portal/bff/internal/models"
)

func TestReportPDFSnapshot(t *testing.T) {
	c := models.NewCabinet()
	note := "Синтетическая запись"
	for _, day := range []string{"2026-03-01", "2026-03-02"} {
		_, err := c.SaveEntry("", models.DiaryData{Date: day, Notes: &note}, func() string { return day })
		if err != nil {
			t.Fatal(err)
		}
	}
	p := PatientCabinet{record: c}
	spec := models.ReportRequest{Kind: "doctor", From: "2026-03-02", To: "2026-03-02", Sections: []string{"diary"}}
	lines, err := reportLines(spec, nil, p)
	if err != nil {
		t.Fatal(err)
	}
	text := strings.Join(lines, "\n")
	if !strings.Contains(text, note) || strings.Contains(text, "2026-03-01") || strings.Contains(text, "Лекарства") {
		t.Fatal("wrong report scope")
	}
	pdf, err := renderPDF(lines)
	if err != nil || !bytes.HasPrefix(pdf, []byte("%PDF-")) || !bytes.Contains(pdf, []byte("/ToUnicode")) {
		t.Fatal("missing Unicode PDF", err)
	}
	ref := models.ResultRef{ID: "source", Version: 3}
	result := models.Result{ResultRef: ref, SurveyMeta: models.SurveyMeta{Disclaimer: "Тестовая оговорка"}}
	spec = models.ReportRequest{Kind: "screening", Result: &ref}
	lines, err = reportLines(spec, &result, PatientCabinet{})
	if err != nil || !strings.Contains(strings.Join(lines, "\n"), result.Disclaimer) {
		t.Fatal("missing source disclaimer")
	}
	result.Version++
	if _, err := reportLines(spec, &result, PatientCabinet{}); err == nil {
		t.Fatal("accepted different result version")
	}
}
