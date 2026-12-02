package models

import (
	"github.com/google/uuid"
	"testing"
	"time"
)

func TestExternalPreferenceDoesNotManufactureDelivery(t *testing.T) {
	c := NewCabinet()
	now := time.Date(2026, 1, 1, 8, 0, 0, 0, time.UTC)
	w := Window{Limit: 20}
	_, err := c.Finish(OnboardingInput{Reminders: ReminderSettings{true, "UTC", []string{"email", "push"}}, Meds: []Regimen{{"M", "D", []string{"07:00", "09:00"}, "2025-12-01", ""}}}, now, uuid.NewString)
	if err != nil {
		t.Fatal(err)
	}
	if c.NoticesAt(false, w, now).Total != 0 {
		t.Fatal("external preference is not an in-app delivery")
	}
	rows, _ := c.Doses(Period{"2025-12-01", "2025-12-01"}, "", "", w, now)
	if rows.Total != 2 {
		t.Fatal("missing course history")
	}
	if err = c.SetRemindersAt(ReminderSettings{true, "UTC", []string{"in_app"}}, now); err != nil {
		t.Fatal(err)
	}
	if c.NoticesAt(false, w, now).Total != 0 {
		t.Fatal("retroactive notices on opt-in")
	}
	future := now.Add(time.Hour)
	rows, _ = c.Doses(Period{}, "", "", w, now)
	if _, err = c.Mark(rows.Items[0].ID, Intake{Status: "taken"}, now); err != nil {
		t.Fatal(err)
	}
	if c.NoticesAt(false, w, future).Total != 0 {
		t.Fatal("already marked at due time")
	}
	next := future.AddDate(0, 0, 1)
	if c.NoticesAt(false, w, next).Total != 2 {
		t.Fatal("next day not due")
	}
	if err = c.SetRemindersAt(ReminderSettings{false, "UTC", []string{}}, next.Add(time.Minute)); err != nil {
		t.Fatal(err)
	}
	if c.NoticesAt(false, w, next.AddDate(0, 0, 2)).Total != 2 {
		t.Fatal("new notice after disabled, or history lost")
	}
}
func TestDoctorSnapshotIncludesOnlyRequestedPeriodAndSections(t *testing.T) {
	c := NewCabinet()
	for _, date := range []string{"2026-01-01", "2026-02-01"} {
		if _, e := c.SaveEntry("", DiaryData{Date: date}, uuid.NewString); e != nil {
			t.Fatal(e)
		}
	}
	got, e := c.DoctorSnapshot(Period{"2026-01-01", "2026-01-31"}, []string{"diary"}, time.Now())
	if e != nil || len(got) != 1 || len(got["diary"].([]DiaryEntry)) != 1 {
		t.Fatal(got, e)
	}
	if _, e = c.DoctorSnapshot(Period{}, []string{"diary"}, time.Now()); e == nil {
		t.Fatal("missing period accepted")
	}
}
