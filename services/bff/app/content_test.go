package app

import (
	"net/http/httptest"
	"portal/bff/cmd/config"
	"testing"
)

func TestProductionContentNeverFallsBackToFixtures(t *testing.T) {
	root, err := config.Root()
	if err != nil {
		t.Fatal(err)
	}
	deps, err := demo(config.Defaults())
	if err != nil {
		t.Fatal(err)
	}
	deps.demo = false
	api, err := build(root, config.Defaults(), deps)
	if err != nil {
		t.Fatal(err)
	}
	for _, path := range []string{"/knowledge-base/articles", "/knowledge-base/articles/rheumatoid-arthritis", "/doctor-route"} {
		w := httptest.NewRecorder()
		api.ServeHTTP(w, httptest.NewRequest("GET", "https://localhost/api/v1"+path, nil))
		if w.Code != 503 {
			t.Errorf("%s: got %d, want unavailable", path, w.Code)
		}
	}
}
