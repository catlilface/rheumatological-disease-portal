package models

type Setting struct {
	ID      string `json:"id"`
	Version uint64 `json:"version"`
	Value   string `json:"value"`
}
type SiteSettings struct {
	Settings map[string]Setting `json:"settings"`
}

type SiteChange struct {
	Field    string `json:"field"`
	Value    string `json:"value"`
	File     []byte `json:"file"`
	Expected int    `json:"expected_version"`
}
