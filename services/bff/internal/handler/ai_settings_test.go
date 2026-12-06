package handler

import (
	"bytes"
	"context"
	"encoding/json"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"strings"
	"testing"

	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"
	"portal/bff/cmd/config"
	ai "portal/bff/internal/gen/aiv1"
	common "portal/bff/internal/gen/commonv1"
	"portal/bff/internal/handler/middleware"
	"portal/bff/internal/models"
)

type settingsIdentity struct{ chatIdentity }

func (s settingsIdentity) Session(ctx context.Context, cookie string) (*models.Login, error) {
	l, err := s.chatIdentity.Session(ctx, cookie)
	if err == nil {
		l.Roles = []string{cookie}
	}
	return l, err
}

type settingsRPC struct {
	ai.AiServiceClient
	calls int
	key   *string
	fail  bool
	t     *testing.T
}

func (s *settingsRPC) check(ctx context.Context, c *common.RequestContext) {
	s.calls++
	md, _ := metadata.FromOutgoingContext(ctx)
	if got := md.Get("authorization"); len(got) != 1 || got[0] != "Bearer admin" || !uuid7(c.GetRequestId()) || c.GetActor().GetSubjectId() != "trusted-owner" || c.GetActor().GetSessionId() != "trusted-session" {
		s.t.Fatal("invalid trusted request context")
	}
}
func (s *settingsRPC) GetAISettings(ctx context.Context, r *ai.GetAISettingsRequest, _ ...grpc.CallOption) (*ai.AISettings, error) {
	s.check(ctx, r.Context)
	return &ai.AISettings{TimeoutSeconds: 45, MaxOutputTokens: 1024, MaxHistoryPairs: 10, MaxContextChars: 24000}, nil
}
func (s *settingsRPC) UpdateAISettings(ctx context.Context, r *ai.UpdateAISettingsRequest, _ ...grpc.CallOption) (*ai.AISettings, error) {
	s.check(ctx, r.Context)
	s.key = r.ApiKey
	if s.fail {
		return nil, status.Error(codes.InvalidArgument, "test-key-canary")
	}
	r.Settings.HasApiKey = r.GetApiKey() != ""
	return r.Settings, nil
}
func TestAdminAISettings(t *testing.T) {
	spec, err := loadContract(os.DirFS("../../../../contracts/http"))
	if err != nil {
		t.Fatal(err)
	}
	cfg := config.Settings{Hosts: []string{"*"}}
	cfg.HTTP.MaxBodyBytes = 4096
	a := &API{cfg: cfg, mux: http.NewServeMux(), pending: spec, auth: settingsIdentity{}}
	rpc := &settingsRPC{t: t}
	a.AISettings(rpc)
	var logs bytes.Buffer
	old := slog.Default()
	slog.SetDefault(slog.New(slog.NewTextHandler(&logs, nil)))
	t.Cleanup(func() { slog.SetDefault(old) })
	h := middleware.Browser(a.mux, cfg, apiBase)
	const body = `{"enabled":true,"hostname":"https://provider.test","model":"sample","timeout_seconds":1.5,"max_output_tokens":512,"max_history_pairs":2,"max_context_chars":2048`
	const secret = "test-key-canary"
	request := func(method, path, role, body string, trusted bool, want int) map[string]any {
		t.Helper()
		req := httptest.NewRequest(method, path, strings.NewReader(body))
		req.AddCookie(&http.Cookie{Name: sessionCookieName, Value: role})
		if trusted {
			req.Header.Set("Origin", "http://"+req.Host)
			req.Header.Set(portalRequestHeader, "1")
		}
		w := httptest.NewRecorder()
		h.ServeHTTP(w, req)
		if strings.Contains(w.Body.String(), secret) || strings.Contains(logs.String(), secret) {
			t.Fatal("key exposed")
		}
		if w.Code != want || w.Header().Get("Cache-Control") != "no-store" {
			t.Fatalf("%s %s: status %d cache %q", method, path, w.Code, w.Header().Get("Cache-Control"))
		}
		var v map[string]any
		if err := json.Unmarshal(w.Body.Bytes(), &v); err != nil {
			t.Fatal(err)
		}
		return v
	}
	const path = "/api/v1/admin/ai-settings"
	for _, method := range []string{"GET", "PUT"} {
		request(method, path, "", body+"}", true, 401)
		request(method, path, "patient", body+"}", true, 403)
	}
	request("PUT", path, "admin", body+"}", false, 403)
	request("PUT", path, "admin", body+`,"has_api_key":true}`, true, 422)
	if rpc.calls != 0 {
		t.Fatal("unauthorized or invalid request reached RPC")
	}
	got := request("GET", path, "admin", "", true, 200)
	if len(got) != 8 || got["enabled"] != false || got["has_api_key"] != false {
		t.Fatal("missing default settings")
	}
	got = request("PUT", path, "admin", body+`,"api_key":"`+secret+`"}`, true, 200)
	if rpc.key == nil || *rpc.key != secret || got["timeout_seconds"] != 1.5 || got["has_api_key"] != true || len(got) != 8 {
		t.Fatal("invalid replacement")
	}
	request("PUT", path, "admin", body+"}", true, 200)
	if rpc.key != nil {
		t.Fatal("omission overwrote key")
	}
	request("PUT", path, "admin", body+`,"api_key":""}`, true, 200)
	if rpc.key == nil || *rpc.key != "" {
		t.Fatal("explicit empty lost")
	}
	rpc.fail = true
	request("PUT", path, "admin", body+"}", true, 422)
}
