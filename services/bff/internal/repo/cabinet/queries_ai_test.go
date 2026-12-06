package cabinet

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"crypto/x509/pkix"
	"slices"
	"testing"
	"time"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/credentials"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/peer"
	"google.golang.org/grpc/status"
	pb "portal/bff/internal/gen/cabinetv1"
	"portal/bff/internal/models"
	"portal/bff/internal/service"
)

type factsIAM struct {
	personalIAM
	login         service.Login
	deny, expired string
	reads         []string
}

func (a *factsIAM) Session(context.Context, string) (*service.Login, error) { return &a.login, nil }
func (a *factsIAM) Check(_ context.Context, l *service.Login, action string, r models.Resource, owner string) (time.Time, error) {
	a.reads = append(a.reads, action)
	if r != models.Ref("cabinet", l.Actor.ID) || owner != l.Actor.ID || action == a.deny {
		return time.Time{}, models.Fail(models.Forbidden, "DENIED")
	}
	if action == a.expired {
		return time.Now().Add(-time.Hour), nil
	}
	return time.Now().Add(time.Hour), nil
}
func factsCaller(cn string) context.Context {
	cert := &x509.Certificate{Subject: pkix.Name{CommonName: cn}}
	ctx := peer.NewContext(context.Background(), &peer.Peer{AuthInfo: credentials.TLSInfo{State: tls.ConnectionState{VerifiedChains: [][]*x509.Certificate{{cert}}}}})
	return metadata.NewIncomingContext(ctx, metadata.Pairs("authorization", "Bearer session"))
}
func TestAIClinicalFactsRead(t *testing.T) {
	auth := &factsIAM{login: service.Login{Actor: &models.Actor{Kind: models.MemberActor, ID: uid(), Consent: true}, SessionID: uid()}}
	q := &pb.CabinetQuery{SessionId: auth.login.SessionID, Action: "aiClinicalFacts", Target: uid()}
	o := &Owner{IAM: auth} // No DB: denied reads must never reach storage.
	check := func(cn string, want codes.Code) {
		t.Helper()
		_, err := o.Read(factsCaller(cn), q)
		if status.Code(err) != want {
			t.Fatalf("got %v; want %s", err, want)
		}
	}
	check("reporting", codes.PermissionDenied)
	reads := []string{"getOnboarding", "listMedications", "listDoses", "listDiaryEntries"}
	for _, read := range reads {
		auth.deny = read
		check("bff", codes.PermissionDenied)
	}
	auth.deny = ""
	auth.expired = "listDoses"
	check("bff", codes.Unavailable)
	auth.expired = ""
	auth.login.Actor.Consent = false
	check("bff", codes.PermissionDenied)
	auth.login.Actor.Consent = true
	auth.reads = nil
	o.DB = personalOwner(t, &auth.personalIAM).DB
	view, err := o.Read(factsCaller("bff"), q)
	if err != nil {
		t.Fatal(err)
	}
	if !slices.Equal(auth.reads, reads) || string(view.Json) != `{"diary":[],"medications":[],"recorded_doses":[]}` {
		t.Fatalf("unexpected reads %v or projection %s", auth.reads, view.Json)
	}
}
