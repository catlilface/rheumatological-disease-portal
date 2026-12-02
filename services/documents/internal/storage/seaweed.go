package storage

import (
	"bytes"
	"context"
	"fmt"
	"io"
	"net/http"
	"net/url"
	wire "portal/reportwire"
	"strings"

	"portal/documents/internal/documents"
)

type Seaweed struct {
	Base *url.URL
	HTTP *http.Client
}

// PutReport replaces one private, deterministic object even after an ambiguous timeout.
func (s Seaweed) PutReport(ctx context.Context, id string, data []byte) error {
	if !validID(id) || len(data) > wire.MaxPDF || !bytes.HasPrefix(data, []byte("%PDF-")) {
		return documents.ErrObjectSize
	}
	target := *s.Base
	target.Path = strings.TrimRight(target.Path, "/") + "/report/" + id
	req, e := http.NewRequestWithContext(ctx, http.MethodPut, target.String(), bytes.NewReader(data))
	if e != nil {
		return e
	}
	req.Header.Set("Content-Type", "application/pdf")
	res, e := s.HTTP.Do(req)
	if e != nil {
		return e
	}
	defer res.Body.Close()
	if res.StatusCode/100 != 2 {
		return documents.ErrUnavailable
	}
	return nil
}

func (s Seaweed) Open(ctx context.Context, key string) (io.ReadCloser, error) {
	if key == "" || strings.HasPrefix(key, "/") {
		return nil, documents.ErrUnavailable
	}
	for _, part := range strings.Split(key, "/") {
		if part == "." || part == ".." || part == "" {
			return nil, documents.ErrUnavailable
		}
	}
	target := *s.Base
	target.Path = strings.TrimRight(target.Path, "/") + "/" + key
	target.RawPath = ""
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, target.String(), nil)
	if err != nil {
		return nil, documents.ErrUnavailable
	}
	resp, err := s.HTTP.Do(req)
	if err != nil {
		return nil, documents.ErrUnavailable
	}
	if resp.StatusCode != http.StatusOK {
		_ = resp.Body.Close()
		return nil, fmt.Errorf("%w: object storage returned HTTP %d", documents.ErrUnavailable, resp.StatusCode)
	}
	return resp.Body, nil
}
