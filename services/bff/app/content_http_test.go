package app

import (
	"bytes"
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
	js "github.com/santhosh-tekuri/jsonschema/v6"
	"go.yaml.in/yaml/v4"
	"portal/bff/cmd/config"
	"portal/bff/internal/models"
	"portal/bff/internal/repo/archive"
	contentrpc "portal/bff/internal/repo/content"
	"portal/bff/internal/repo/iam"
	"portal/bff/internal/testpg"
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
	journal, e := archive.Open(testpg.DSN(t))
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

func contentHTTPContract(t *testing.T, definition string) *js.Schema {
	t.Helper()
	root, err := config.Root()
	if err != nil {
		t.Fatal(err)
	}
	data, err := os.ReadFile(filepath.Join(root, config.ContractDir, config.SchemaFile))
	if err != nil {
		t.Fatal(err)
	}
	var document map[string]any
	if err = yaml.Unmarshal(data, &document); err != nil {
		t.Fatal(err)
	}
	encoded, err := json.Marshal(document)
	if err != nil {
		t.Fatal(err)
	}
	resource, err := js.UnmarshalJSON(bytes.NewReader(encoded))
	if err != nil {
		t.Fatal(err)
	}
	compiler := js.NewCompiler()
	compiler.AssertFormat()
	const location = "https://contract.invalid/schemas.yaml"
	if err = compiler.AddResource(location, resource); err != nil {
		t.Fatal(err)
	}
	schema, err := compiler.Compile(location + "#/$defs/" + definition)
	if err != nil {
		t.Fatal(err)
	}
	return schema
}

func TestLegacyContentHTTPContract(t *testing.T) {
	api, _ := liveContentAPI(t)
	id := os.Getenv("CONTENT_TEST_LEGACY_MATERIAL")
	if id == "" {
		t.Fatal("requires the pre-003 material fixture")
	}
	request := func(method, path, body string, cookie *http.Cookie) *httptest.ResponseRecorder {
		r := httptest.NewRequest(method, "https://localhost/api/v1"+path, strings.NewReader(body))
		r.Header.Set("Origin", "https://localhost")
		r.Header.Set("X-Portal-Request", "1")
		r.Header.Set("Content-Type", "application/json")
		if cookie != nil {
			r.AddCookie(cookie)
		}
		w := httptest.NewRecorder()
		api.ServeHTTP(w, r)
		if w.Code != http.StatusOK {
			t.Fatalf("HTTP %d: %s", w.Code, w.Body.String())
		}
		return w
	}
	credentials, err := json.Marshal(map[string]string{"email": os.Getenv("CONTENT_HTTP_EDITOR_EMAIL"), "password": "test-read-password"})
	if err != nil {
		t.Fatal(err)
	}
	login := request("POST", "/auth/session", string(credentials), nil)
	var cookie *http.Cookie
	for _, candidate := range login.Result().Cookies() {
		if candidate.Name == "portal_session" {
			cookie = candidate
		}
	}
	if cookie == nil {
		t.Fatal("no editor access cookie")
	}
	schema := contentHTTPContract(t, "MaterialRevision")
	for _, revision := range []struct {
		name, suffix, status string
		version              int
	}{
		{"current", "", "published", 2},
		{"draft history", "/versions/1", "draft", 1},
		{"published history", "/versions/2", "published", 2},
	} {
		t.Run(revision.name, func(t *testing.T) {
			w := request("GET", "/content/materials/"+id+revision.suffix, "", cookie)
			var document map[string]any
			if err := json.Unmarshal(w.Body.Bytes(), &document); err != nil {
				t.Fatal(err)
			}
			if err := schema.Validate(document); err != nil {
				t.Fatalf("legacy HTTP response violates MaterialRevision: %v\n%s", err, w.Body.String())
			}
			content := document["content"].(map[string]any)
			if value, exists := content["source_version"]; !exists || value != nil {
				t.Fatalf("unknown legacy source_version must be present as null: %s", w.Body.String())
			}
			if document["material_id"] != id || document["version"] != float64(revision.version) || document["status"] != revision.status {
				t.Fatalf("legacy revision identity/status changed: %s", w.Body.String())
			}
			if _, invented := document["published_at"]; invented {
				t.Fatalf("legacy publication date was invented: %s", w.Body.String())
			}
		})
	}
	// Read-side unknown provenance must not relax create or update inputs.
	body := map[string]any{"kind": "article", "slug": "contract-source-version", "editorial_code": "contract-source-version",
		"source_version": "1.0", "section": "diseases", "title": "Contract title", "summary": "Summary",
		"body_markdown": "Body", "sources": []any{}, "template_version": "content-v1"}
	for _, definition := range []string{"ContentBody", "CreateMaterial", "UpdateMaterial"} {
		t.Run(definition+" request source version", func(t *testing.T) {
			schema := contentHTTPContract(t, definition)
			var input any = body
			if definition != "ContentBody" {
				input = map[string]any{"content": body}
				if definition == "UpdateMaterial" {
					input.(map[string]any)["expected_version"] = float64(1)
				}
			}
			body["source_version"] = "1.0"
			if err := schema.Validate(input); err != nil {
				t.Fatalf("valid write fixture rejected: %v", err)
			}
			for _, missing := range []any{nil, ""} {
				body["source_version"] = missing
				if err := schema.Validate(input); err == nil {
					t.Fatalf("%s accepted source_version=%#v", definition, missing)
				}
			}
		})
	}
}

type httpRequest func(string, string, string, string, *http.Cookie) *httptest.ResponseRecorder

func contentHTTPHelpers(t *testing.T, api http.Handler) (httpRequest, func(*httptest.ResponseRecorder, int), func(string) *http.Cookie, func(string, *http.Cookie, string) models.Operation) {
	t.Helper()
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
	return request, expect, signin, pollState
}

func TestContentHTTPSelfListRejectionAndResubmission(t *testing.T) {
	api, _ := liveContentAPI(t)
	request, expect, signin, pollState := contentHTTPHelpers(t, api)
	editor, admin := signin("editor"), signin("admin")
	slug := "rejection-" + uuid.Must(uuid.NewV7()).String()
	body := models.ContentBody{Kind: "article", Slug: slug, EditorialCode: slug, SourceVersion: "1", Section: "diseases", Title: "Rejection workflow", Summary: "Summary", BodyMarkdown: "Body", TemplateVersion: "1", Sources: []models.Source{{Title: "Source", URL: "https://example.org/source"}}}
	encoded, _ := json.Marshal(body)
	w := request("POST", "/content/materials", `{"content":`+string(encoded)+`}`, uuid.NewString(), editor)
	expect(w, 202)
	op := pollState(w.Header().Get("Location"), editor, "succeeded")
	id := op.Resources[0].ID
	path := "/content/materials/" + id
	expect(request("GET", "/content/materials", "", "", nil), 401)
	expect(request("GET", "/content/materials", "", "", admin), 403)
	expect(request("GET", "/content/materials?status=unknown", "", "", editor), 422)
	w = request("POST", path+"/submissions", `{"expected_version":1}`, uuid.NewString(), editor)
	expect(w, 202)
	pollState(w.Header().Get("Location"), editor, "succeeded")
	rejection := `{"expected_version":2,"reason":"Уточните источники."}`
	expect(request("POST", path+"/rejections", rejection, uuid.NewString(), editor), 403)
	expect(request("POST", path+"/rejections", `{"expected_version":2,"reason":"   "}`, uuid.NewString(), admin), 422)
	w = request("POST", path+"/rejections", rejection, uuid.NewString(), admin)
	expect(w, 202)
	pollState(w.Header().Get("Location"), admin, "succeeded")
	w = request("GET", "/content/materials?status=rejected&limit=1", "", "", editor)
	expect(w, 200)
	var page map[string]any
	if err := json.Unmarshal(w.Body.Bytes(), &page); err != nil {
		t.Fatal(err)
	}
	if err := contentHTTPContract(t, "MyMaterialPage").Validate(page); err != nil {
		t.Fatalf("self list contract: %v", err)
	}
	items := page["items"].([]any)
	if len(items) != 1 || items[0].(map[string]any)["id"] != id || items[0].(map[string]any)["rejection_reason"] != "Уточните источники." {
		t.Fatalf("lost current rejected material: %s", w.Body)
	}
	if w.Header().Get("Cache-Control") != "no-store" {
		t.Fatal("private list may be cached")
	}
	expect(request("GET", "/knowledge-base/articles/"+slug, "", "", nil), 404)
	w = request("GET", path+"/versions/2", "", "", editor)
	expect(w, 200)
	var old models.MaterialRevision
	if err := json.Unmarshal(w.Body.Bytes(), &old); err != nil || old.Status != "under_review" || old.RejectionReason != "" {
		t.Fatal("rejection overwrote history")
	}
	w = request("PUT", path, `{"expected_version":3,"content":`+string(encoded)+`}`, uuid.NewString(), editor)
	expect(w, 202)
	pollState(w.Header().Get("Location"), editor, "succeeded")
	w = request("POST", path+"/submissions", `{"expected_version":4}`, uuid.NewString(), editor)
	expect(w, 202)
	pollState(w.Header().Get("Location"), editor, "succeeded")
	w = request("GET", path, "", "", editor)
	expect(w, 200)
	var current models.MaterialRevision
	if err := json.Unmarshal(w.Body.Bytes(), &current); err != nil || current.Status != "under_review" || current.RejectionReason != "" || current.Version != 5 {
		t.Fatalf("resubmission failed: %s", w.Body)
	}
}

func TestContentHTTPFlow(t *testing.T) {
	api, reads := liveContentAPI(t)
	revisionContract := contentHTTPContract(t, "MaterialRevision")
	request, expect, signin, pollState := contentHTTPHelpers(t, api)
	editor, admin := signin("editor"), signin("admin")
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
		current := request("GET", "/content/materials/"+op.Resources[0].ID, "", "", editor)
		expect(current, 200)
		var document map[string]any
		if err := json.Unmarshal(current.Body.Bytes(), &document); err != nil {
			t.Fatal(err)
		}
		if err := revisionContract.Validate(document); err != nil {
			t.Fatalf("normal HTTP response violates MaterialRevision: %v", err)
		}
		if document["content"].(map[string]any)["source_version"] != "1.0" {
			t.Fatalf("known source version changed: %s", current.Body.String())
		}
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
