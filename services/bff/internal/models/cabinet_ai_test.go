package models

import (
	"encoding/json"
	"strings"
	"testing"
	"time"
)

func TestAIClinicalFactsAllowlist(t *testing.T) {
	c := NewCabinet()
	secret := "PRIVATE"
	c.name, c.firstName, c.lastName, c.email, c.snils = secret, secret, secret, secret, &secret
	diagnosis := " рА "
	c.diagnosis = &diagnosis
	c.meds[secret] = Medication{secret, Regimen{Name: "MTX", Dose: "7,5 мг", Starts: "2026-01-01", Times: []string{"08:00"}}}
	c.meds[secret+"2"] = Medication{secret + "2", Regimen{Name: "MTX " + secret, Dose: "10 mg " + secret, Starts: "2026-01-02", Times: []string{"19:30"}}}
	now := time.Date(2026, 1, 2, 8, 0, 0, 0, time.UTC)
	c.slots[secret] = Dose{ID: secret, Medication: secret, Scheduled: now, Marked: &now, Status: "missed", Note: &secret}
	c.slots["corrupt"] = Dose{Status: secret, Marked: &now}
	c.diary[secret] = DiaryEntry{secret, DiaryData{Date: "2026-01-02", Pain: 8, Stiffness: 10, Swollen: 1, Tender: 2, Fatigue: 4, Flare: true, Notes: &secret}}
	c.notices[secret] = Notification{Text: secret}
	raw, err := json.Marshal(c.AIClinicalFacts())
	if err != nil {
		t.Fatal(err)
	}
	want := `{"diagnosis":"rheumatoid arthritis","diary":[{"entry_date":"2026-01-02","fatigue":4,"flare":true,"pain_vas":8,"stiffness_minutes":10,"swollen_joint_count":1,"tender_joint_count":2}],"medications":[{"dose":"7.5 mg","local_times":["08:00"],"medication_ref":1,"name":"methotrexate","starts_on":"2026-01-01"},{"dose":"unrecognized","local_times":["19:30"],"medication_ref":2,"name":"unrecognized","starts_on":"2026-01-02"}],"recorded_doses":[{"marked_at":"2026-01-02T08:00:00Z","medication_ref":1,"scheduled_at":"2026-01-02T08:00:00Z","status":"missed"}]}`
	if string(raw) != want {
		t.Errorf("unexpected projection: %s", raw)
	}
	diagnosis = "РА: " + secret
	if c.AIClinicalFacts()["diagnosis"] != "unrecognized" {
		t.Fatal("matched partial diagnosis")
	}
	c.diary[secret] = DiaryEntry{Data: DiaryData{Date: secret}}
	c.meds[secret] = Medication{Regimen: Regimen{Starts: secret, Ends: secret, Times: []string{secret}}}
	c.diary["numeric"] = DiaryEntry{Data: DiaryData{Date: "2026-01-03", Swollen: 987654321}}
	raw, err = json.Marshal(c.AIClinicalFacts())
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(string(raw), "987654321") {
		t.Fatal("unbounded joint count leaked")
	}
	if strings.Contains(string(raw), secret) {
		t.Fatal("noncanonical date/time leaked")
	}
}
