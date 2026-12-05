package models

import (
	"encoding/json"
	"regexp"
)

var snilsDigits = regexp.MustCompile(`^[0-9]{11}$`)
var snilsFormatted = regexp.MustCompile(`^[0-9]{3}-[0-9]{3}-[0-9]{3} [0-9]{2}$`)

// SNILS is an optional integration requisite, never an authentication identifier.
type SNILSInput struct {
	SNILS *string `json:"snils"`
}

func (x *SNILSInput) UnmarshalJSON(raw []byte) error {
	var fields map[string]json.RawMessage
	if err := json.Unmarshal(raw, &fields); err != nil {
		return Fail(Invalid, "INVALID_SNILS")
	}
	value, ok := fields["snils"]
	if !ok || len(fields) != 1 {
		return Fail(Invalid, "INVALID_SNILS")
	}
	var snils *string
	if err := json.Unmarshal(value, &snils); err != nil {
		return Fail(Invalid, "INVALID_SNILS")
	}
	x.SNILS = snils
	return x.Validate()
}
func (x SNILSInput) Normalized() (*string, error) {
	if x.SNILS == nil || *x.SNILS == "" {
		return nil, nil
	}
	value := *x.SNILS
	if snilsDigits.MatchString(value) {
		value = value[:3] + "-" + value[3:6] + "-" + value[6:9] + " " + value[9:]
	} else if !snilsFormatted.MatchString(value) {
		return nil, Fail(Invalid, "INVALID_SNILS")
	}
	return &value, nil
}
func (x SNILSInput) Validate() error { _, err := x.Normalized(); return err }
func (c *Cabinet) SetSNILS(x SNILSInput) error {
	value, err := x.Normalized()
	if err != nil {
		return err
	}
	c.snils = value
	return nil
}

func (c Cabinet) HasSNILS(value string) bool { return c.snils != nil && *c.snils == value }
