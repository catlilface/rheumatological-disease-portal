package handler

import (
	"net/http"
	pb "portal/bff/internal/gen/cabinetv1"
	"regexp"
	"time"

	"portal/bff/internal/models"
	"portal/bff/internal/service"
)

type credentials struct {
	Email, Password string
	Consent         service.MedicalConsent `json:"medical_data_consent"`
}

const (
	sessionCookieName = "portal_session"
	refreshCookieName = "portal_refresh"
	refreshCookiePath = apiBase + "/auth/session"
)

var emailPattern = regexp.MustCompile(`^[^\s@]+@[^\s@]+\.[^\s@]+$`)

func (x credentials) Validate() error {
	if !emailPattern.MatchString(x.Email) {
		return invalid("body.email")
	}
	return nil
}

func principal(l *service.Login) models.Principal {
	return models.Principal{
		Kind: l.Actor.Kind, Roles: l.Roles, SessionID: l.SessionID, SessionExpiresAt: l.Expires,
		HasMedicalConsent: l.Actor.Consent, PublicationRestriction: l.PublicationRestriction,
	}
}

func sessionCookies(c *call, l *service.Login) {
	for _, refresh := range []bool{false, true} {
		cookie := http.Cookie{Name: sessionCookieName, Path: "/", Secure: true, HttpOnly: true, SameSite: http.SameSiteLaxMode}
		if refresh {
			cookie.Name = refreshCookieName
			cookie.Path = refreshCookiePath
			cookie.SameSite = http.SameSiteStrictMode
		}
		if l != nil {
			cookie.Expires = l.AccessExpires
			cookie.Value = l.Access
			if refresh {
				cookie.Expires = l.Expires
				cookie.Value = l.Refresh
			}
		} else {
			cookie.MaxAge = -1
			cookie.Expires = time.Unix(1, 0)
		}
		c.header.Add("Set-Cookie", cookie.String())
	}
}

func (c *call) issue(status int, l *service.Login, err error) (any, error) {
	if err != nil {
		return nil, err
	}
	c.status = status
	sessionCookies(c, l)
	return principal(l), nil
}

func (a *API) identity() {
	a.publicationRestrictions()
	a.on(opGetMedicalDataPolicy, public, func(c *call) (any, error) {
		return map[string]string{
			"version":      service.PolicyVersion,
			"text":         "Демонстрационное согласие. Используйте только вымышленные данные.",
			"document_url": "/policy/personal-info-agreement.pdf",
		}, nil
	})
	a.on(opCreateGuestSession, public, func(c *call) (any, error) {
		l, e := a.auth.Guest(c.ctx, c.id(idempotencyHeader), c.accessCookie)
		return c.issue(http.StatusCreated, l, e)
	})
	a.on(opRegisterPatient, public, bind(func(c *call, x credentials) (any, error) {
		l, e := a.auth.Register(c.ctx, c.id(idempotencyHeader), c.accessCookie, x.Email, x.Password, x.Consent)
		return c.issue(http.StatusCreated, l, e)
	}))
	a.on(opSetAccountRole, current, bind(func(c *call, x struct{ Email, Role string }) (any, error) {
		if err := a.auth.SetRole(c.ctx, c.accessCookie, x.Email, x.Role); err != nil {
			return nil, err
		}
		c.status = http.StatusNoContent
		return nil, nil
	}))
	a.on(opSignIn, public, bind(func(c *call, x credentials) (any, error) {
		l, e := a.auth.SignIn(c.ctx, x.Email, x.Password)
		return c.issue(http.StatusOK, l, e)
	}))
	a.on(opGetPrincipal, current, func(c *call) (any, error) {
		c.header.Set("Cache-Control", "no-store")
		return principal(c.login), nil
	})
	a.on(opRefreshSession, public, func(c *call) (any, error) {
		l, e := a.auth.Rotate(c.ctx, c.refreshCookie, c.id(idempotencyHeader))
		return c.issue(http.StatusOK, l, e)
	})
	a.on(opSignOut, current, func(c *call) (any, error) {
		if err := a.auth.Revoke(c.ctx, c.accessCookie); err != nil {
			return nil, err
		}
		sessionCookies(c, nil)
		c.status = http.StatusNoContent
		return nil, nil
	})
	a.on(opAcceptMedicalConsent, registered, bind(func(c *call, consent models.MedicalConsent) (any, error) {
		if !consent.Accepted {
			return nil, invalid("body.accepted")
		}
		if consent.Version != service.PolicyVersion {
			return nil, models.Fail(models.Invalid, "CONSENT_VERSION_MISMATCH")
		}
		if err := a.auth.AcceptConsent(c.ctx, c.accessCookie, consent.Version); err != nil {
			return nil, err
		}
		c.status = http.StatusNoContent
		return nil, nil
	}))
	a.on(opWithdrawMedicalConsent, registered, func(c *call) (any, error) {
		c.status = http.StatusNoContent
		return nil, a.auth.WithdrawConsent(c.ctx, c.accessCookie)
	})
	a.on(opGetOperation, current, func(c *call) (any, error) {
		if c.id("owner") == "cabinet" && a.cabinet != nil {
			c.header.Set("Cache-Control", "no-store")
			return a.cabinet.Read(c.ctx, c.login, &pb.CabinetQuery{Action: "getOperation", Target: c.id("operation_id")})
		}
		if c.id("owner") == "screening" && !a.demo {
			c.header.Set("Cache-Control", "no-store")
			return a.remoteScreening.Operation(c.ctx, c.login, c.id("operation_id"))
		}
		if c.id("owner") == "community" && !a.demo {
			c.header.Set("Cache-Control", "no-store")
			if a.community == nil {
				return nil, contentUnavailable()
			}
			return a.community.CommunityRead(c.ctx, c.login, opGetOperation, c.id("operation_id"), c.window)
		}
		if c.id("owner") == "content" {
			c.header.Set("Cache-Control", "no-store")
			if a.editorial == nil {
				return nil, contentUnavailable()
			}
			return a.editorial.Operation(c.ctx, c.login, c.id("operation_id"))
		}
		if !a.demo && reportOperation(c) {
			if a.reportDocs == nil {
				return nil, models.Fail(models.Unavailable, "REPORTS_UNAVAILABLE")
			}
			return a.reportDocs.Operation(c.ctx, c.login, c.id("owner"), c.id("operation_id"))
		}
		return a.commands.Get(c.actor, c.id("owner"), c.id("operation_id"))
	})
}
