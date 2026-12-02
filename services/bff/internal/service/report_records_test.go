package service

import (
	"encoding/json"
	"strings"
	"testing"

	"portal/bff/internal/models"
)

func TestDoctorReportUsesSelectedHistoricalCourseAndFailsClosedOnMissingSection(t *testing.T) {
	raw := json.RawMessage(`{"medications":[{"medication_id":"course","regimen":{"name":"Синтетический препарат","dose_text":"тест","starts_on":"2025-01-01"},"effective_from":"2026-03-01T22:00:00Z","effective_until":"2026-03-03T21:00:00Z","timezone":"Europe/Moscow"}]}`)
	s := models.ReportRequest{Kind: "doctor", From: "2026-03-01", To: "2026-03-06", Sections: []string{"medications"}}
	records, e := DecodeReportRecords(raw, s.Sections)
	if e != nil {
		t.Fatal(e)
	}
	lines, e := SelectedReportLines(s, nil, records)
	if e != nil {
		t.Fatal(e)
	}
	text := strings.Join(lines, "\n")
	if !strings.Contains(text, "2026-03-02 — 2026-03-03") || strings.Contains(text, "Дневник") {
		t.Fatal(text)
	}
	if _, e = DecodeReportRecords(raw, []string{"diary"}); e == nil {
		t.Fatal("missing section accepted")
	}
	if _, e = DecodeReportRecords(json.RawMessage(`{"diary":[]}`), []string{"diary"}); e != nil {
		t.Fatal(e)
	}
}
