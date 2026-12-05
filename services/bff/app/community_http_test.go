package app

import (
	"encoding/json"
	"fmt"
	"net/http"
	"os"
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
	if len(post.Resources) != 1 || !strings.Contains(get(path+"/posts", nil, 200), "Reply") {
		t.Fatal("reply needs moderation or is missing")
	}
	flag := run("POST", "/community/flags", fmt.Sprintf(`{"target":{"kind":"topic","id":%q},"reason":"Test flag"}`, topic.TopicID), patient, "succeeded")
	decide(flag, "dismiss", 1, "succeeded")
	get(path, nil, 200)
	unpublished := run("POST", topics, `{"title":"Rejected","body":"Unpublished"}`, patient, "succeeded")
	decide(unpublished, "reject", 1, "succeeded")
	get(topics+"/"+unpublished.Resources[0].ID, nil, 404)

	// Bans preserve login, replay old receipts, and block only new authoring.
	var accounts struct {
		Items []struct {
			ID          string                        `json:"id"`
			Restriction models.PublicationRestriction `json:"publication_restriction"`
		} `json:"items"`
	}
	if err := json.Unmarshal([]byte(get("/admin/accounts?email="+os.Getenv("CONTENT_HTTP_PATIENT_EMAIL"), admin, 200)), &accounts); err != nil || len(accounts.Items) != 1 {
		t.Fatal("missing patient directory entry")
	}
	uid := accounts.Items[0].ID
	banPath := "/admin/accounts/" + uid + "/publication-restriction"
	banKey := uuid.NewString()
	boundary := fmt.Sprintf(`{"active":true,"reason":%q}`, " "+strings.Repeat("x", 500)+" ")
	expect(request("PUT", banPath, boundary, uuid.NewString(), admin), 200)
	for _, who := range []*http.Cookie{patient, editor} {
		expect(request("PUT", banPath, `{"active":true,"reason":"Spam"}`, uuid.NewString(), who), 403)
	}
	for range 2 {
		expect(request("PUT", banPath, `{"active":true,"reason":"Spam"}`, banKey, admin), 200)
	}
	if !strings.Contains(get("/auth/session", patient, 200), `"active":true`) {
		t.Fatal("session does not show ban")
	}
	if !strings.Contains(get("/admin/accounts?email="+os.Getenv("CONTENT_HTTP_PATIENT_EMAIL"), admin, 200), `"active":true`) {
		t.Fatal("directory does not show ban")
	}
	for _, endpoint := range []string{topics, path + "/posts"} {
		body := `{"body":"Forbidden"}`
		if endpoint == topics {
			body = `{"title":"Forbidden","body":"Forbidden"}`
		}
		w := request("POST", endpoint, body, uuid.NewString(), patient)
		expect(w, 403)
		if !strings.Contains(w.Body.String(), "PUBLICATION_BANNED") {
			t.Fatal("ban is not distinguished from access denial")
		}
	}
	flagWhileBanned := run("POST", "/community/flags", fmt.Sprintf(`{"target":{"kind":"post","id":%q},"reason":"Still allowed"}`, post.Resources[0].ID), patient, "succeeded")
	if !strings.Contains(get(cases, admin, 200), `"author_id":"`+uid+`"`) {
		t.Fatal("admin cannot identify the message author")
	}
	decide(flagWhileBanned, "dismiss", 1, "succeeded")
	expect(request("PUT", banPath, `{"active":false,"reason":"Appeal"}`, uuid.NewString(), admin), 200)
	// Replaying the original ban does not undo the newer unban.
	expect(request("PUT", banPath, `{"active":true,"reason":"Spam"}`, banKey, admin), 200)
	if !strings.Contains(get("/auth/session", patient, 200), `"active":false`) {
		t.Fatal("old ban applied again")
	}
	run("POST", path+"/posts", `{"body":"Allowed again"}`, patient, "succeeded")

	postPath := path + "/posts/" + post.Resources[0].ID
	expect(request("DELETE", postPath, `{"reason":"Spam"}`, uuid.NewString(), patient), 403)
	expect(request("DELETE", postPath, `{"reason":"Spam"}`, uuid.NewString(), editor), 403)
	wrongParent := topics + "/" + uuid.Must(uuid.NewV7()).String() + "/posts/" + post.Resources[0].ID
	if run("DELETE", wrongParent, `{"reason":"Spam"}`, admin, "rejected").Error.Code != "NOT_FOUND" {
		t.Fatal("delete accepted a false parent")
	}
	run("DELETE", postPath, `{"reason":"Spam"}`, admin, "succeeded")
	if strings.Contains(get(path+"/posts", nil, 200), `"body":"Reply"`) {
		t.Fatal("deleted reply visible")
	}
	if strings.Contains(get(path, nil, 200), "author_id") {
		t.Fatal("public response discloses subject ID")
	}
	// Direct deletion also works for pending topics, without a complaint.
	pending := run("POST", topics, `{"title":"Pending removal","body":"Pending"}`, patient, "succeeded")
	run("DELETE", topics+"/"+pending.Resources[0].ID, `{"reason":"Spam"}`, admin, "succeeded")
	if decide(pending, "approve", 1, "rejected").Error.Code != "NOT_FOUND" {
		t.Fatal("deleted pending topic approved")
	}
	if !strings.Contains(get("/admin/accounts/"+uid+"/content", admin, 200), `"topic_id":"`+topic.TopicID+`"`) {
		t.Fatal("author directory omits parent topic")
	}
	// Editor bans must also prevent saving articles and routes.
	var editors struct {
		Items []struct {
			ID string `json:"id"`
		} `json:"items"`
	}
	if err := json.Unmarshal([]byte(get("/admin/accounts?email="+os.Getenv("CONTENT_HTTP_EDITOR_EMAIL"), admin, 200)), &editors); err != nil || len(editors.Items) != 1 {
		t.Fatal("missing editor")
	}
	editorBan := "/admin/accounts/" + editors.Items[0].ID + "/publication-restriction"
	expect(request("PUT", editorBan, `{"active":true,"reason":"Spam"}`, uuid.NewString(), admin), 200)
	for _, kind := range []string{"article", "doctor_route"} {
		body := fmt.Sprintf(`{"content":{"kind":%q,"slug":"ban-test","editorial_code":"BAN","source_version":"1.0","section":"diseases","disease_tag":"","title":"Banned","summary":"Test","body_markdown":"Test","template_version":"content-v1","sources":[{"title":"Test","url":"https://example.org/source"}]}}`, kind)
		if kind == "doctor_route" {
			body = strings.Replace(body, `"section":"diseases"`, `"section":""`, 1)
		}
		w := request("POST", "/content/materials", body, uuid.NewString(), editor)
		expect(w, 403)
		if !strings.Contains(w.Body.String(), "PUBLICATION_BANNED") {
			t.Fatal("editor ban lost")
		}
	}
	expect(request("PUT", editorBan, `{"active":false,"reason":"Appeal"}`, uuid.NewString(), admin), 200)
	flag = run("POST", "/community/flags", fmt.Sprintf(`{"target":{"kind":"topic","id":%q},"reason":"Second flag"}`, topic.TopicID), patient, "succeeded")
	decide(flag, "hide", 1, "succeeded")
	get(path, nil, 404)
	get(path+"/posts", nil, 404)
	if strings.Contains(get(cases, admin, 200), flag.Resources[1].ID) {
		t.Fatal("closed flag still open")
	}
	run("DELETE", path, `{"reason":"Confirm hidden"}`, admin, "succeeded")
}
