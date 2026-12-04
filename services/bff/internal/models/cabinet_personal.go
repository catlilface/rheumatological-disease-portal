package models

import (
	"encoding/json"
	"net/mail"
	"regexp"
	"strings"
	"unicode"
	"unicode/utf8"
)

// Match the address shape accepted by the HTTP sign-in adapter as well as
// parsing its syntax, so an accepted edit remains usable for signing in.
var personalEmail = regexp.MustCompile(`^[^\s@]+@[^\s@]+\.[^\s@]+$`)

// PersonalInformationInput is a patch: omitted fields retain their values.
// SNILSSet distinguishes an omitted SNILS from an explicit null (clear).
type PersonalInformationInput struct {
	FirstName *string `json:"first_name,omitempty"`
	LastName  *string `json:"last_name,omitempty"`
	Email     *string `json:"email,omitempty"`
	SNILS     *string `json:"snils,omitempty"`
	SNILSSet  bool    `json:"-"`
}

func (x *PersonalInformationInput) UnmarshalJSON(raw []byte) error {
	*x = PersonalInformationInput{}
	var fields map[string]json.RawMessage
	if json.Unmarshal(raw, &fields) != nil || len(fields) == 0 {
		return Fail(Invalid, "VALIDATION_ERROR")
	}
	for key, value := range fields {
		var target **string
		switch key {
		case "first_name":
			target = &x.FirstName
		case "last_name":
			target = &x.LastName
		case "email":
			target = &x.Email
		case "snils":
			target, x.SNILSSet = &x.SNILS, true
		default:
			return Fail(Invalid, "VALIDATION_ERROR")
		}
		if json.Unmarshal(value, target) != nil || (key != "snils" && *target == nil) {
			return Fail(Invalid, "VALIDATION_ERROR")
		}
	}
	return x.Validate()
}

func (x PersonalInformationInput) Validate() error {
	if x.FirstName == nil && x.LastName == nil && x.Email == nil && !x.SNILSSet {
		return Fail(Invalid, "VALIDATION_ERROR")
	}
	for _, value := range []*string{x.FirstName, x.LastName} {
		if value != nil && (strings.TrimSpace(*value) == "" || utf8.RuneCountInString(*value) > 120 || strings.ContainsFunc(*value, unicode.IsControl)) {
			return Fail(Invalid, "VALIDATION_ERROR")
		}
	}
	if x.Email != nil {
		// Match IAM's Unicode whitespace and ASCII control-character checks.
		invalidCharacters := strings.ContainsFunc(*x.Email, func(ch rune) bool {
			return unicode.IsSpace(ch) || ch < 32 || ch == 127
		})
		parsed, err := mail.ParseAddress(*x.Email)
		if err != nil || parsed.Address != *x.Email || len(*x.Email) > 254 || !personalEmail.MatchString(*x.Email) || invalidCharacters {
			return Fail(Invalid, "VALIDATION_ERROR")
		}
	}
	if x.SNILSSet {
		return (SNILSInput{SNILS: x.SNILS}).Validate()
	}
	return nil
}

func (c *Cabinet) SetPersonalInformation(x PersonalInformationInput) error {
	if err := x.Validate(); err != nil {
		return err
	}
	if x.SNILSSet {
		if err := c.SetSNILS(SNILSInput{SNILS: x.SNILS}); err != nil {
			return err
		}
	}
	if x.FirstName != nil {
		c.firstName = strings.TrimSpace(*x.FirstName)
	}
	if x.LastName != nil {
		c.lastName = strings.TrimSpace(*x.LastName)
	}
	if x.Email != nil {
		c.email = *x.Email
	}
	if x.FirstName != nil || x.LastName != nil {
		c.name = strings.TrimSpace(c.lastName + " " + c.firstName)
	}
	return nil
}
