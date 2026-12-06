package app

import (
	"context"
	"encoding/json"
	pb "portal/bff/internal/gen/cabinetv1"
	"portal/bff/internal/handler"
	"portal/bff/internal/models"
	"portal/bff/internal/repo"
	"portal/bff/internal/service"
	"testing"
	"time"
)

type chatCabinetProbe struct {
	handler.CabinetOwner
	want *models.Login
	t    *testing.T
}

func (c chatCabinetProbe) Read(_ context.Context, l *models.Login, q *pb.CabinetQuery) (json.RawMessage, error) {
	if l != c.want || q.Action != "aiClinicalFacts" || q.Target != "" {
		c.t.Fatal("incorrect private clinical facts query")
	}
	return json.RawMessage(`{"diary":[]}`), nil
}

type chatScreeningProbe struct{ chatScreeningOwner }

func TestChatSourcesUsePrivateCabinetQuery(t *testing.T) {
	login := &models.Login{Actor: &models.Actor{ID: "alice"}, Access: "private", SessionID: "session"}
	sources := remoteChatSources(chatScreeningProbe{}, chatCabinetProbe{want: login, t: t})
	raw, err := sources.Cabinet(context.Background(), login)
	if err != nil || string(raw) != `{"diary":[]}` {
		t.Fatal(err)
	}
}
func TestDemoChatSourcesReadOnlyPatientRecords(t *testing.T) {
	records := repo.New[string, *models.Cabinet]()
	c := models.NewCabinet()
	d := "gout"
	if _, err := c.Finish(models.OnboardingInput{Diagnosis: &d, Reminders: c.Reminders()}, time.Now(), nil); err != nil {
		t.Fatal(err)
	}
	records.Put("alice", c)
	results := repo.New[service.OwnedResult, models.Result]()
	for _, owner := range []string{"alice", "bob"} {
		for v := 1; v <= 2; v++ {
			r := models.Result{ResultRef: models.ResultRef{ID: owner, Version: v}}
			results.Put(service.OwnedResult{Owner: owner, ResultRef: r.ResultRef}, r)
		}
	}
	s := demoChatSources(service.Screening{Results: results}, service.Cabinets{Records: records}, results)
	l := &models.Login{Actor: &models.Actor{ID: "alice", Kind: models.MemberActor, Consent: true}}
	ctx := context.Background()
	p, err := s.History(ctx, l, models.Window{Limit: 1})
	if err != nil || p.Total != 2 || len(p.Items) != 1 || p.Items[0].ID != "alice" || p.Items[0].Version != 2 {
		t.Fatal(p, err)
	}
	if _, err := s.Exact(ctx, l, models.ResultRef{ID: "bob", Version: 1}); err == nil {
		t.Fatal("foreign exact result")
	}
	raw, err := s.Cabinet(ctx, l)
	if err != nil {
		t.Fatal(err)
	}
	var fact map[string]any
	if err := json.Unmarshal(raw, &fact); err != nil || fact["diagnosis"] != d {
		t.Fatal("wrong patient cabinet", err)
	}
}
