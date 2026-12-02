package models

import (
	"encoding/json"
	"github.com/google/uuid"
	"testing"
	"time"
)

func TestCourseDueAndStoppedHistory(t *testing.T) {
	c := NewCabinet()
	start := time.Date(2026, 3, 7, 12, 0, 0, 0, time.UTC)
	w := Window{Limit: 20}
	refs, err := c.Finish(OnboardingInput{Reminders: ReminderSettings{true, "America/New_York", []string{"in_app"}}, Meds: []Regimen{{"M", "D", []string{"09:00"}, "2026-03-07", "2026-03-09"}}}, start, uuid.NewString)
	if err != nil {
		t.Fatal(err)
	}
	rows, err := c.Doses(Period{"2026-03-07", "2026-03-10"}, "", "", w, start)
	if err != nil || rows.Total != 3 {
		t.Fatalf("course: %+v %v", rows, err)
	}
	if rows.Items[1].Scheduled.Hour() != 13 || rows.Items[2].Scheduled.Hour() != 14 {
		t.Fatalf("DST: %+v", rows.Items)
	}
	if got := c.NoticesAt(false, w, start); got.Total != 0 {
		t.Fatal("premature reminder")
	}
	due := rows.Items[2].Scheduled
	notes := c.NoticesAt(true, w, due)
	if notes.Total != 1 || notes.Items[0].Dose != rows.Items[2].ID {
		t.Fatal(notes)
	}
	if _, err = c.ReadAt(notes.Items[0].ID, due); err != nil {
		t.Fatal(err)
	}
	if _, err = c.Mark(rows.Items[2].ID, Intake{Status: "taken"}, due); err != nil {
		t.Fatal(err)
	}
	if err = c.StopMedication(refs[0].ID, due.Add(time.Minute)); err != nil {
		t.Fatal(err)
	}
	raw, _ := json.Marshal(c)
	copy := NewCabinet()
	if err = json.Unmarshal(raw, copy); err != nil {
		t.Fatal(err)
	}
	rows, _ = copy.Doses(Period{"2026-03-07", "2026-03-10"}, "", "", w, due)
	if rows.Total != 1 || rows.Items[0].Status != "taken" {
		t.Fatal(rows)
	}
	if got := copy.NoticesAt(true, w, due.AddDate(0, 0, 4)); got.Total != 0 {
		t.Fatal(got)
	}
}
