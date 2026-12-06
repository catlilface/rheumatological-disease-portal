package handler

import (
	"context"
	"net/http"
	"net/http/httptest"
	"os"
	"testing"

	"portal/bff/internal/models"
	"portal/bff/internal/service"
)

type communityReader struct {
	CommunityPort
	login *service.Login
}

func (r *communityReader) CommunityRead(_ context.Context, login *service.Login, _, _ string, _ models.Window) (any, error) {
	r.login = login
	return nil, nil
}

func TestCommunityReadsForwardOptionalLogin(t *testing.T) {
	spec, err := loadContract(os.DirFS("../../../../contracts/http"))
	if err != nil {
		t.Fatal(err)
	}
	tx := &watchedTransaction{}
	a := &API{mux: http.NewServeMux(), pending: spec, auth: checkedIdentity{t: t, tx: tx}}
	reader := &communityReader{}
	a.RemoteCommunity(reader)
	const topics = "/api/v1/community/topics"
	const topic = topics + "/01939123-0000-7000-8000-000000000001"
	for _, path := range []string{topics, topic, topic + "/posts"} {
		for _, signedIn := range []bool{true, false} {
			req := httptest.NewRequest("GET", path, nil)
			if signedIn {
				req.AddCookie(&http.Cookie{Name: sessionCookieName, Value: "token"})
			}
			w := httptest.NewRecorder()
			a.mux.ServeHTTP(w, req)
			if w.Code != http.StatusOK || (reader.login != nil) != signedIn || (signedIn && reader.login.Actor.ID != "patient") {
				t.Fatalf("%s signedIn=%t: status=%d login=%v", path, signedIn, w.Code, reader.login)
			}
		}
	}
}
