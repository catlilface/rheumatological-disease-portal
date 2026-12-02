package app

import (
	"encoding/json"
	"fmt"
	"net/http"
	"strings"
	"testing"

	"github.com/google/uuid"
	"portal/bff/internal/models"
)

// Driven by the isolated Content delivery suite with real PostgreSQL, Kafka, IAM and mTLS.
func TestCommunityHTTPFlow(t *testing.T) {
	api, _ := liveContentAPI(t)
	request, expect, signin, poll := contentHTTPHelpers(t, api)
	patient, admin, editor := signin("patient"), signin("admin"), signin("editor")
	topics, cases := "/community/topics", "/moderation/cases"
	get := func(path string, c *http.Cookie, status int) string {
		w := request("GET", path, "", "", c)
		expect(w, status)
		return w.Body.String()
	}
	expect(request("POST", topics, `{"title":"Test","body":"Pending"}`, uuid.NewString(), nil), 401)
	get(cases, editor, 403)
	get(cases, patient, 403)
	var empty models.Page[models.Message]
	if err := json.Unmarshal([]byte(get(topics, nil, 200)), &empty); err != nil || empty.Total != 0 || empty.Items == nil {
		t.Fatal("fresh community must start empty")
	}
	run := func(method, path, body string, c *http.Cookie, want string) models.Operation {
		key := uuid.NewString()
		w := request(method, path, body, key, c)
		expect(w, 202)
		location := w.Header().Get("Location")
		replay := request(method, path, body, key, c)
		expect(replay, 202)
		if replay.Header().Get("Location") != location {
			t.Fatal("unstable receipt")
		}
		op := poll(location, c, want)
		get(strings.TrimPrefix(location, "/api/v1"), editor, 404)
		return op
	}
	submit := run("POST", topics, `{"title":"Test","body":"Pending"}`, patient, "succeeded")
	path := topics + "/" + submit.Resources[0].ID
	get(path, nil, 404)
	get(path+"/posts", nil, 404)
	decide := func(op models.Operation, action string, version int, state string) models.Operation {
		return run("PUT", cases+"/"+op.Resources[1].ID+"/decision", fmt.Sprintf(`{"action":%q,"reason":"Test reason","expected_version":%d}`, action, version), admin, state)
	}
	if !strings.Contains(get(cases, admin, 200), submit.Resources[1].ID) {
		t.Fatal("submission missing from queue")
	}
	if decide(submit, "approve", 2, "rejected").Error.Code != "CASE_VERSION_CONFLICT" {
		t.Fatal("stale decision accepted")
	}
	if decide(submit, "hide", 1, "rejected").Error.Code != "INVALID_MODERATION_ACTION" {
		t.Fatal("hide accepted for a submission")
	}
	decide(submit, "approve", 1, "succeeded")
	if decide(submit, "reject", 1, "rejected").Error.Code != "NOT_FOUND" {
		t.Fatal("closed decision changed")
	}
	var topic models.Message
	if err := json.Unmarshal([]byte(get(path, nil, 200)), &topic); err != nil || topic.Alias == "" || topic.Body != "Pending" {
		t.Fatal("missing published topic")
	}
	post := run("POST", path+"/posts", `{"body":"Reply"}`, patient, "succeeded")
	if strings.Contains(get(path+"/posts", nil, 200), "Reply") {
		t.Fatal("pending reply published")
	}
	decide(post, "approve", 1, "succeeded")
	if !strings.Contains(get(path+"/posts", nil, 200), "Reply") {
		t.Fatal("approved reply missing")
	}
	flag := run("POST", "/community/flags", fmt.Sprintf(`{"target":{"kind":"topic","id":%q},"reason":"Test flag"}`, topic.TopicID), patient, "succeeded")
	decide(flag, "dismiss", 1, "succeeded")
	get(path, nil, 200)
	unpublished := run("POST", path+"/posts", `{"body":"Unpublished"}`, patient, "succeeded")
	decide(unpublished, "reject", 1, "succeeded")
	if strings.Contains(get(path+"/posts", nil, 200), "Unpublished") {
		t.Fatal("rejected reply visible")
	}
	flag = run("POST", "/community/flags", fmt.Sprintf(`{"target":{"kind":"topic","id":%q},"reason":"Second flag"}`, topic.TopicID), patient, "succeeded")
	decide(flag, "hide", 1, "succeeded")
	get(path, nil, 404)
	get(path+"/posts", nil, 404)
	if strings.Contains(get(cases, admin, 200), flag.Resources[1].ID) {
		t.Fatal("closed flag still open")
	}
}
