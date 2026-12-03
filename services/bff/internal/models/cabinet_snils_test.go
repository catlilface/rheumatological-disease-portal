package models

import (
	"encoding/json"
	"testing"
	"time"
)

func TestSNILSOptionalNormalizationAndValidation(t *testing.T) {
	for _, tc := range []struct {
		input   string
		want    *string
		invalid bool
	}{
		{`{"snils":null}`, nil, false}, {`{"snils":""}`, nil, false},
		{`{"snils":"00100200304"}`, ptrSNILS("001-002-003 04"), false},
		{`{"snils":"123-456-789 01"}`, ptrSNILS("123-456-789 01"), false},
		{`{}`, nil, true}, {`{"snils":12345678901}`, nil, true},
		{`{"snils":"1234567890"}`, nil, true}, {`{"snils":"123456789012"}`, nil, true},
		{`{"snils":"123-456-789-01"}`, nil, true}, {`{"snils":"123-456-789 0a"}`, nil, true},
		{`{"snils":"１２３４５６７８９０１"}`, nil, true}, {`{"snils":" 12345678901"}`, nil, true},
	} {
		t.Run(tc.input, func(t *testing.T) {
			c := NewCabinet()
			var in SNILSInput
			err := json.Unmarshal([]byte(tc.input), &in)
			if err == nil {
				err = c.SetSNILS(in)
			}
			if tc.invalid {
				if err == nil {
					t.Fatal("invalid SNILS accepted")
				}
				return
			}
			if err != nil {
				t.Fatal(err)
			}
			got := c.Onboarding().SNILS
			if (got == nil) != (tc.want == nil) || got != nil && *got != *tc.want {
				t.Fatalf("got %v, want %v", got, tc.want)
			}
		})
	}
}
func ptrSNILS(v string) *string { return &v }

func TestSNILSSurvivesSerializationAndOnboarding(t *testing.T) {
	c := NewCabinet()
	if err := c.SetSNILS(SNILSInput{SNILS: ptrSNILS("00100200304")}); err != nil {
		t.Fatal(err)
	}
	if _, err := c.Finish(OnboardingInput{Name: "Patient", Reminders: ReminderSettings{Timezone: "UTC", Channels: []string{}}}, time.Now(), func() string { return "id" }); err != nil {
		t.Fatal(err)
	}
	raw, err := json.Marshal(c)
	if err != nil {
		t.Fatal(err)
	}
	restored := NewCabinet()
	if err = json.Unmarshal(raw, restored); err != nil {
		t.Fatal(err)
	}
	if got := restored.Onboarding().SNILS; got == nil || *got != "001-002-003 04" {
		t.Fatal("SNILS lost on restart/onboarding")
	}
	if err = restored.SetSNILS(SNILSInput{}); err != nil {
		t.Fatal(err)
	}
	if restored.Onboarding().SNILS != nil {
		t.Fatal("SNILS not cleared")
	}
	if restored.Onboarding().Name != "Patient" || !restored.Onboarding().Completed {
		t.Fatal("unrelated profile fields changed")
	}
}
func TestLegacySnapshotHasNoSNILS(t *testing.T) {
	c := NewCabinet()
	raw, _ := json.Marshal(c)
	var fields map[string]json.RawMessage
	_ = json.Unmarshal(raw, &fields)
	delete(fields, "SNILS")
	raw, _ = json.Marshal(fields)
	if err := json.Unmarshal(raw, c); err != nil {
		t.Fatal(err)
	}
	if c.Onboarding().SNILS != nil {
		t.Fatal("legacy profile acquired SNILS")
	}
}
