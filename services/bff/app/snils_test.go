package app

import (
	"encoding/json"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/google/uuid"
	"portal/bff/cmd/config"
	"portal/bff/internal/models"
)

func TestPatientPersonalInformationUpdateClearUniquenessAndValidation(t *testing.T) {
	root, err := config.Root()
	if err != nil {
		t.Fatal(err)
	}
	identity := &testPatient{subject: uuid.Must(uuid.NewV7()).String()}
	api, err := build(root, config.Defaults(), dependencies{auth: identity, demo: true})
	if err != nil {
		t.Fatal(err)
	}
	send := func(method, path, body, key string, want int) *httptest.ResponseRecorder {
		t.Helper()
		r := httptest.NewRequest(method, "https://localhost"+path, strings.NewReader(body))
		r.Header.Set("Origin", "https://localhost")
		r.Header.Set("X-Portal-Request", "1")
		r.Header.Set("X-Portal-Session", testSession)
		if key != "" {
			r.Header.Set("Idempotency-Key", key)
		}
		w := httptest.NewRecorder()
		api.ServeHTTP(w, r)
		if w.Code != want {
			t.Fatalf("%s %s: %d want %d: %s", method, path, w.Code, want, w.Body.String())
		}
		return w
	}
	command := func(body, key, state string) models.Operation {
		t.Helper()
		r := send("PUT", "/api/v1/me/personal-information/edit", body, key, 202)
		var receipt struct {
			StatusURL string `json:"status_url"`
		}
		if err := json.Unmarshal(r.Body.Bytes(), &receipt); err != nil {
			t.Fatal(err)
		}
		var op models.Operation
		if err := json.Unmarshal(send("GET", receipt.StatusURL, "", "", 200).Body.Bytes(), &op); err != nil {
			t.Fatal(err)
		}
		if op.State != state {
			t.Fatalf("state %s want %s", op.State, state)
		}
		return op
	}
	profile := func() models.Onboarding {
		t.Helper()
		var p models.Onboarding
		if err := json.Unmarshal(send("GET", "/api/v1/me/onboarding", "", "", 200).Body.Bytes(), &p); err != nil {
			t.Fatal(err)
		}
		return p
	}
	if profile().SNILS != nil {
		t.Fatal("new patient must not have SNILS")
	}
	first := identity.subject
	key := uuid.NewString()
	body := `{"first_name":"Анна","last_name":"Иванова","email":"anna@example.org","snils":"00100200304"}`
	op := command(body, key, "succeeded")
	if command(body, key, "succeeded").ID != op.ID {
		t.Fatal("retry changed operation")
	}
	if p := profile(); p.SNILS == nil || *p.SNILS != "001-002-003 04" {
		t.Fatal("SNILS was not normalized")
	}
	if p := profile(); p.FirstName != "Анна" || p.LastName != "Иванова" || p.Email != "anna@example.org" {
		t.Fatalf("personal information was not saved: %+v", p)
	}
	for _, invalid := range []string{`{}`, `{"snils":"123"}`, `{"snils":12345678901}`, `{"snils":"123-456-789-01"}`, `{"snils":"00100200304","owner_id":"other"}`, `{"first_name":null}`, `{"last_name":" "}`, `{"email":"invalid"}`, `{"email":"mail@localhost"}`} {
		send("PUT", "/api/v1/me/personal-information/edit", invalid, uuid.NewString(), 422)
	}
	for _, email := range []string{"a\u00a0b@example.com", "a\u0085b@example.com", "a\u2028b@example.com", "a\u202fb@example.com", "a\x1fb@example.com"} {
		invalid, _ := json.Marshal(map[string]string{"email": email})
		unusedKey := uuid.NewString()
		response := send("PUT", "/api/v1/me/personal-information/edit", string(invalid), unusedKey, 422)
		var problem models.Problem
		if err := json.Unmarshal(response.Body.Bytes(), &problem); err != nil || problem.Code != "VALIDATION_ERROR" {
			t.Fatalf("missing synchronous validation error: %s", response.Body.String())
		}
		if p := profile(); p.Email != "anna@example.org" {
			t.Fatal("invalid email changed the profile")
		}
		// A rejected body must not reserve the command's idempotency key.
		command(`{"email":"anna@example.org"}`, unusedKey, "succeeded")
	}
	identity.subject = uuid.Must(uuid.NewV7()).String()
	if profile().SNILS != nil {
		t.Fatal("SNILS leaked across patients")
	}
	rejected := command(`{"snils":"001-002-003 04"}`, uuid.NewString(), "rejected")
	if rejected.Error == nil || rejected.Error.Code != "SNILS_ALREADY_EXISTS" {
		t.Fatal("missing safe duplicate outcome")
	}
	second := identity.subject
	identity.subject = first
	command(`{"snils":null}`, uuid.NewString(), "succeeded")
	if profile().SNILS != nil {
		t.Fatal("SNILS not cleared")
	}
	identity.subject = second
	command(`{"snils":"00100200304"}`, uuid.NewString(), "succeeded")
	command(`{"snils":""}`, uuid.NewString(), "succeeded")
	if profile().SNILS != nil {
		t.Fatal("empty SNILS not cleared")
	}
	longNames, _ := json.Marshal(map[string]string{"first_name": strings.Repeat("А", 120), "last_name": strings.Repeat("Б", 120)})
	command(string(longNames), uuid.NewString(), "succeeded")
	send("PUT", "/api/v1/me/onboarding", `{"diagnosis":null,"medications":[],"reminders":{"enabled":false,"timezone":"UTC","channels":[]}}`, uuid.NewString(), 202)
	read := send("GET", "/api/v1/me/onboarding", "", "", 200)
	var document any
	if err := json.Unmarshal(read.Body.Bytes(), &document); err != nil {
		t.Fatal(err)
	}
	if err := contentHTTPContract(t, "Onboarding").Validate(document); err != nil {
		t.Fatalf("personal information violates response contract: %v", err)
	}
	if !profile().Completed || profile().FirstName != strings.Repeat("А", 120) {
		t.Fatal("clinical onboarding changed personal information")
	}
	command(`{"first_name":"Пётр"}`, uuid.NewString(), "succeeded")
	if p := profile(); !p.Completed || p.FirstName != "Пётр" || p.LastName != strings.Repeat("Б", 120) {
		t.Fatal("cannot edit completed profile or patch erased fields")
	}
	send("PUT", "/api/v1/me/snils", `{"snils":null}`, uuid.NewString(), 404)
}
