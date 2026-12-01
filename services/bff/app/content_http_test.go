package app

import (
	"encoding/json"
	"fmt"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"github.com/google/uuid"
	"portal/bff/cmd/config"
	"portal/bff/internal/models"
	"portal/bff/internal/repo/archive"
	contentrpc "portal/bff/internal/repo/content"
	"portal/bff/internal/repo/iam"
)

// Invoked by Content's disposable PostgreSQL/Kafka/mTLS integration runner.
func liveContentAPI(t *testing.T) (http.Handler, *contentrpc.Client) {
	t.Helper()
	address := os.Getenv("CONTENT_HTTP_ADDRESS")
	if address == "" {
		t.Skip("requires Content integration runner")
	}
	root, e := config.Root()
	if e != nil {
		t.Fatal(e)
	}
	tls := os.Getenv("CONTENT_HTTP_TLS")
	auth, e := iam.Dial(os.Getenv("CONTENT_HTTP_IAM"), tls)
	if e != nil {
		t.Fatal(e)
	}
	reads, e := contentrpc.Dial(address, tls)
	if e != nil {
		t.Fatal(e)
	}
	t.Cleanup(func() { reads.Close() })
	journal, e := archive.Open(filepath.Join(t.TempDir(), "content.db"))
	if e != nil {
		t.Fatal(e)
	}
	t.Cleanup(func() { journal.Close() })
	sender, stop, e := startContentCommands(config.ContentCommands{Enabled: true, Brokers: os.Getenv("CONTENT_TEST_KAFKA_BROKERS"), Topic: os.Getenv("CONTENT_TEST_TOPIC_PREFIX") + ".commands", CommandKeyFile: os.Getenv("CONTENT_TEST_COMMAND_KEY_FILE")}, journal)
	if e != nil {
		t.Fatal(e)
	}
	t.Cleanup(stop)
	api, e := build(root, config.Defaults(), dependencies{auth: auth, archive: journal, contentCommands: sender, contentReads: reads})
	if e != nil {
		t.Fatal(e)
	}
	return api, reads
}

func TestServeContentImporter(t *testing.T) {
	ready := os.Getenv("CONTENT_IMPORT_TEST_ENDPOINT")
	if ready == "" {
		t.Skip("requires Content integration runner")
	}
	api, _ := liveContentAPI(t)
	server := httptest.NewServer(api)
	t.Cleanup(server.Close)
	if e := os.WriteFile(ready, []byte(server.URL), 0600); e != nil {
		t.Fatal(e)
	}
	deadline := time.Now().Add(180 * time.Second)
	for time.Now().Before(deadline) {
		if _, e := os.Stat(ready + ".stop"); e == nil {
			return
		}
		time.Sleep(100 * time.Millisecond)
	}
	t.Fatal("importer fixture did not stop")
}

func TestContentHTTPFlow(t *testing.T) {
	api, reads := liveContentAPI(t)
	request := func(method, path, body, key string, cookie *http.Cookie) *httptest.ResponseRecorder {
		r := httptest.NewRequest(method, "https://localhost/api/v1"+path, strings.NewReader(body))
		r.Header.Set("Origin", "https://localhost")
		r.Header.Set("X-Portal-Request", "1")
		r.Header.Set("Content-Type", "application/json")
		if key != "" {
			r.Header.Set("Idempotency-Key", key)
		}
		if cookie != nil {
			r.AddCookie(cookie)
		}
		w := httptest.NewRecorder()
		api.ServeHTTP(w, r)
		return w
	}
	expect := func(w *httptest.ResponseRecorder, code int) {
		t.Helper()
		if w.Code != code {
			t.Fatalf("HTTP %d, want %d: %s", w.Code, code, w.Body.String())
		}
	}
	signin := func(role string) *http.Cookie {
		data, _ := json.Marshal(map[string]string{"email": os.Getenv("CONTENT_HTTP_" + strings.ToUpper(role) + "_EMAIL"), "password": "test-read-password"})
		w := request("POST", "/auth/session", string(data), "", nil)
		expect(w, 200)
		for _, cookie := range w.Result().Cookies() {
			if cookie.Name == "portal_session" {
				return cookie
			}
		}
		t.Fatal("no access cookie")
		return nil
	}
	editor, admin := signin("editor"), signin("admin")
	pollState := func(location string, cookie *http.Cookie, wanted string) models.Operation {
		deadline := time.Now().Add(20 * time.Second)
		for time.Now().Before(deadline) {
			path := strings.TrimPrefix(location, "/api/v1")
			w := request("GET", path, "", "", cookie)
			if w.Code == 404 {
				time.Sleep(30 * time.Millisecond)
				continue
			}
			expect(w, 200)
			var op models.Operation
			if e := json.Unmarshal(w.Body.Bytes(), &op); e != nil {
				t.Fatal(e)
			}
			if op.State == wanted {
				return op
			}
			if op.State == "failed" || op.State == "rejected" {
				t.Fatalf("operation: %s", w.Body.String())
			}
			time.Sleep(30 * time.Millisecond)
		}
		t.Fatal("operation did not finish")
		return models.Operation{}
	}
	poll := func(location string, cookie *http.Cookie) models.Operation {
		return pollState(location, cookie, "succeeded")
	}
	tag := uuid.Must(uuid.NewV7()).String()
	slug := "test-" + tag
	content := func(kind, slug string) string {
		b := models.ContentBody{Kind: kind, Slug: slug, EditorialCode: slug, SourceVersion: "1.0", Title: "Synthetic integration material", Summary: "Synthetic summary", BodyMarkdown: "Synthetic body", Sources: []models.Source{{Title: "Test source", URL: "https://example.org/source"}}, TemplateVersion: "content-v1"}
		if kind == "article" {
			b.Section = "diseases"
			b.DiseaseTag = tag
		}
		data, _ := json.Marshal(b)
		return string(data)
	}
	create := func(kind, slug string) (string, string) {
		body := `{"content":` + content(kind, slug) + `}`
		key := uuid.Must(uuid.NewV7()).String()
		if kind == "article" {
			oversized := strings.Replace(body, "Synthetic body", strings.Repeat("x", 999_600), 1)
			rejected := request("POST", "/content/materials", oversized, key, editor)
			expect(rejected, http.StatusUnprocessableEntity)
			var problem models.Problem
			if err := json.Unmarshal(rejected.Body.Bytes(), &problem); err != nil || problem.Code != "VALIDATION_ERROR" {
				t.Fatalf("unexpected response for oversized command: %s", rejected.Body)
			}
		}
		w := request("POST", "/content/materials", body, key, editor)
		expect(w, 202)
		location := w.Header().Get("Location")
		replay := request("POST", "/content/materials", body, key, editor)
		expect(replay, 202)
		if replay.Header().Get("Location") != location {
			t.Fatal("unstable HTTP receipt")
		}
		op := poll(location, editor)
		if len(op.Resources) != 1 {
			t.Fatal("missing created reference")
		}
		expect(request("GET", strings.TrimPrefix(location, "/api/v1"), "", "", admin), 404)
		return op.Resources[0].ID, location
	}
	transition := func(id, action string, v int, cookie *http.Cookie) {
		w := request("POST", "/content/materials/"+id+"/"+action, fmt.Sprintf(`{"expected_version":%d}`, v), uuid.Must(uuid.NewV7()).String(), cookie)
		expect(w, 202)
		poll(w.Header().Get("Location"), cookie)
	}
	id, _ := create("article", slug)
	path := "/content/materials/" + id
	conflictKey := uuid.NewString()
	conflict := request("POST", path+"/submissions", `{"expected_version":99}`, conflictKey, editor)
	expect(conflict, 202)
	rejected := pollState(conflict.Header().Get("Location"), editor, "rejected")
	if rejected.Error == nil || rejected.Error.Code != "MATERIAL_VERSION_CONFLICT" {
		t.Fatal("version conflict was not recorded by Content")
	}
	expect(request("POST", path+"/submissions", `{"expected_version":100}`, conflictKey, editor), 409)
	expect(request("GET", path, "", "", editor), 200)
	expect(request("GET", "/knowledge-base/articles/"+slug, "", "", nil), 404)
	expect(request("POST", path+"/publications", `{"expected_version":1}`, uuid.NewString(), editor), 403)
	expect(request("PUT", path, `{"expected_version":1,"content":`+content("article", slug)+`}`, uuid.NewString(), admin), 403)
	expect(request("POST", "/content/materials", `{"content":`+content("article", slug)+`,"metadata":{"actor":"forged"}}`, uuid.NewString(), editor), 422)
	transition(id, "submissions", 1, editor)
	transition(id, "approvals", 2, admin)
	transition(id, "publications", 3, admin)
	w := request("GET", "/knowledge-base/articles/"+slug, "", "", nil)
	expect(w, 200)
	var article models.Article
	if e := json.Unmarshal(w.Body.Bytes(), &article); e != nil {
		t.Fatal(e)
	}
	if article.Version != 4 || article.Reviewer.Name != "Редакция портала" || len(article.Sources) != 1 {
		t.Fatal("lost published metadata")
	}
	if w.Header().Get("Cache-Control") != "no-store" {
		t.Fatal("publication may be cached")
	}
	w = request("GET", "/knowledge-base/articles?disease_tag="+tag+"&section=diseases&offset=100", "", "", nil)
	expect(w, 200)
	var page models.Page[models.Summary]
	if e := json.Unmarshal(w.Body.Bytes(), &page); e != nil {
		t.Fatal(e)
	}
	if page.Total != 1 || len(page.Items) != 0 {
		t.Fatal("lost filtered total")
	}
	w = request("GET", path+"/versions/1", "", "", admin)
	expect(w, 200)
	var old models.MaterialRevision
	json.Unmarshal(w.Body.Bytes(), &old)
	if old.Status != "draft" || old.Version != 1 {
		t.Fatal("lost immutable history")
	}
	w = request("PUT", path, `{"expected_version":4,"content":`+content("article", slug)+`}`, uuid.NewString(), editor)
	expect(w, 202)
	poll(w.Header().Get("Location"), editor)
	expect(request("GET", "/knowledge-base/articles/"+slug, "", "", nil), 404)
	w = request("GET", path, "", "", editor)
	expect(w, 200)
	var draft models.MaterialRevision
	if e := json.Unmarshal(w.Body.Bytes(), &draft); e != nil {
		t.Fatal(e)
	}
	if draft.Version != 5 || draft.Status != "draft" || draft.Reviewer != nil {
		t.Fatal("published edit retained approval")
	}
	transition(id, "submissions", 5, editor)
	transition(id, "approvals", 6, admin)
	transition(id, "publications", 7, admin)
	transition(id, "unpublications", 8, admin)
	expect(request("GET", "/knowledge-base/articles/"+slug, "", "", nil), 404)
	route, _ := create("doctor_route", "route-"+tag)
	transition(route, "submissions", 1, editor)
	transition(route, "approvals", 2, admin)
	transition(route, "publications", 3, admin)
	w = request("GET", "/doctor-route", "", "", nil)
	expect(w, 200)
	var doctor models.DoctorRoute
	json.Unmarshal(w.Body.Bytes(), &doctor)
	if doctor.Version != 4 || doctor.Body != "Synthetic body" {
		t.Fatal("route did not come from Content")
	}
	// Repeating a delete still resolves its original non-tombstone revision.
	deleteKey := uuid.NewString()
	body := `{"expected_version":4}`
	w = request("DELETE", "/content/materials/"+route, body, deleteKey, admin)
	expect(w, 202)
	poll(w.Header().Get("Location"), admin)
	replay := request("DELETE", "/content/materials/"+route, body, deleteKey, admin)
	expect(replay, 202)
	if replay.Header().Get("Location") != w.Header().Get("Location") {
		t.Fatal("delete receipt changed")
	}
	expect(request("GET", "/doctor-route", "", "", nil), 404)
	// A connected production client also fails closed when its channel is closed.
	reads.Close()
	expect(request("GET", "/knowledge-base/articles", "", "", nil), 503)
}
