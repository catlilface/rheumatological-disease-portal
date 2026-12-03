package service_test

import (
	"portal/bff/internal/models"
	"portal/bff/internal/repo"
	"portal/bff/internal/service"
	"testing"
)

type snilsRecords struct {
	repo.Store[string, *models.Cabinet]
	scans int
}

func (s *snilsRecords) Values() []*models.Cabinet { s.scans++; return s.Store.Values() }
func TestReadingCabinetDoesNotEnumerateOtherPatients(t *testing.T) {
	records := &snilsRecords{Store: repo.New[string, *models.Cabinet]()}
	cabinets := service.Cabinets{Records: records}
	patient, err := cabinets.For(&models.Actor{ID: "patient", Kind: "member", Consent: true})
	if err != nil {
		t.Fatal(err)
	}
	if patient.Onboarding().SNILS != nil {
		t.Fatal("unexpected SNILS")
	}
	if records.scans != 0 {
		t.Fatal("reading one cabinet enumerated other patients")
	}
}
