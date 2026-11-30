package storage

import (
	"context"
	"errors"
	"io"
	"net/http"
	"net/url"
	"strings"

	"portal/documents/internal/documents"
)

type Seaweed struct {
	Base *url.URL
	HTTP *http.Client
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
		if resp.StatusCode == http.StatusNotFound {
			return nil, documents.ErrDenied
		}
		return nil, errors.New("object storage returned a failure")
	}
	return resp.Body, nil
}
