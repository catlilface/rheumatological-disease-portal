package models

import (
	"encoding/json"
	"testing"
	"time"
)

func TestPersonalInformationCanChangeAfterOnboarding(t *testing.T) {
	c := NewCabinet()
	_, err := c.Finish(OnboardingInput{Name: "Legacy name", Reminders: ReminderSettings{Timezone: "UTC", Channels: []string{}}}, time.Now(), func() string { return "id" })
	if err != nil {
		t.Fatal(err)
	}
	var in PersonalInformationInput
	if err := json.Unmarshal([]byte(`{"first_name":"Анна","last_name":"Иванова","email":"anna@example.org","snils":"00100200304"}`), &in); err != nil {
		t.Fatal(err)
	}
	if err := c.SetPersonalInformation(in); err != nil {
		t.Fatal(err)
	}
	raw, err := json.Marshal(c)
	if err != nil {
		t.Fatal(err)
	}
	restored := NewCabinet()
	if err := json.Unmarshal(raw, restored); err != nil {
		t.Fatal(err)
	}
	p := restored.Onboarding()
	if p.FirstName != "Анна" || p.LastName != "Иванова" || p.Email != "anna@example.org" || p.SNILS == nil || *p.SNILS != "001-002-003 04" || !p.Completed {
		t.Fatalf("personal information lost: %+v", p)
	}
	if err := json.Unmarshal([]byte(`{"email":"new@example.org"}`), &in); err != nil {
		t.Fatal(err)
	}
	if err := restored.SetPersonalInformation(in); err != nil {
		t.Fatal(err)
	}
	p = restored.Onboarding()
	if p.FirstName != "Анна" || p.SNILS == nil || p.Email != "new@example.org" {
		t.Fatalf("patch erased other fields: %+v", p)
	}
	if err := json.Unmarshal([]byte(`{"snils":null}`), &in); err != nil {
		t.Fatal(err)
	}
	if err := restored.SetPersonalInformation(in); err != nil || restored.Onboarding().SNILS != nil {
		t.Fatal("cannot clear SNILS")
	}
}

func TestPersonalInformationRejectsInvalidPatchWithoutMutation(t *testing.T) {
	for _, raw := range []string{`{}`, `null`, `{"first_name":null}`, `{"last_name":" "}`, `{"email":"bad"}`, `{"email":"mail@localhost"}`, `{"email":null}`, `{"email":"Name <mail@example.org>"}`, `{"snils":123}`, `{"snils":"123"}`, `{"subject_id":"other"}`} {
		t.Run(raw, func(t *testing.T) {
			var in PersonalInformationInput
			if err := json.Unmarshal([]byte(raw), &in); err == nil {
				t.Fatal("accepted invalid personal information")
			}
		})
	}
}
