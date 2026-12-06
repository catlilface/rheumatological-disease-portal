package models

import "time"

type Login struct {
	Actor                  *Actor
	Access, Refresh        string
	Expires, AccessExpires time.Time
	SessionID              string
	Roles                  []string
	PublicationRestriction PublicationRestriction
}

type Account struct {
	Actor *Actor
	Hash  []byte
}

type ReplayKey struct{ Scope, Key, Credential string }

type MedicalConsent struct {
	Version  string `json:"version"`
	Accepted bool   `json:"accepted"`
}

type Principal struct {
	HasMedicalConsent      bool                   `json:"has_medical_consent"`
	SessionID              string                 `json:"session_id"`
	Kind                   string                 `json:"kind"`
	Roles                  []string               `json:"roles"`
	SessionExpiresAt       time.Time              `json:"session_expires_at"`
	PublicationRestriction PublicationRestriction `json:"publication_restriction"`
}

type PublicationRestriction struct {
	Active bool       `json:"active"`
	Reason *string    `json:"reason"`
	Since  *time.Time `json:"since"`
}
