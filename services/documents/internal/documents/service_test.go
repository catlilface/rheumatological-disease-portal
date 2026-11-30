package documents

import (
	"context"
	"crypto/sha256"
	"errors"
	"io"
	"strings"
	"testing"
	"time"
)

type fixture struct {
	document Document
	grant    Grant
	iamErr   error
	opened   bool
	lease    time.Duration
	content  string
}

func (f *fixture) Lookup(context.Context, string, string) (Document, Grant, error) {
	return f.document, f.grant, nil
}
func (f *fixture) Check(context.Context, Actor, Document, string) (time.Time, error) {
	lease := f.lease
	if lease == 0 {
		lease = maxDecisionTTL
	}
	return time.Now().Add(lease), f.iamErr
}
func (f *fixture) Available(context.Context, Actor, string, uint64) (bool, error) {
	return true, nil
}
func (f *fixture) Open(context.Context, string) (io.ReadCloser, error) {
	f.opened = true
	content := f.content
	if content == "" {
		content = "PDF"
	}
	return io.NopCloser(strings.NewReader(content)), nil
}

func TestDownload(t *testing.T) {
	actor := Actor{SubjectID: "owner", SessionID: "session", Token: "token"}
	for _, test := range []struct {
		name, owner  string
		ttl          time.Duration
		iamErr, want error
	}{
		{"owner", "owner", time.Minute, nil, nil},
		{"foreign", "other", time.Minute, nil, ErrDenied},
		{"expired", "owner", -time.Second, nil, ErrDenied},
		{"iam unavailable", "owner", time.Minute, errors.New("timeout"), ErrUnavailable},
	} {
		t.Run(test.name, func(t *testing.T) {
			f := fixture{
				document: Document{ID: "file", OwnerID: test.owner, Size: 3, SHA256: sha256.Sum256([]byte("PDF"))},
				grant:    Grant{ExpiresAt: time.Now().Add(test.ttl)},
				iamErr:   test.iamErr,
			}
			s := Service{Repository: &f, Authority: &f, Source: &f, Objects: &f}
			var received strings.Builder
			err := s.Download(context.Background(), actor, "file", func(context.Context, Document) error {
				return nil
			}, func(_ context.Context, data []byte) error {
				received.Write(data)
				return nil
			})
			if !errors.Is(err, test.want) {
				t.Fatalf("got %v, want %v", err, test.want)
			}
			if test.want == nil && received.String() != "PDF" || test.want != nil && f.opened {
				t.Fatalf("unexpected read: opened=%t, data=%q", f.opened, received.String())
			}
		})
	}
}

func TestDownloadRenewsWithMoreThanOneSecondRemaining(t *testing.T) {
	f := &fixture{
		document: Document{ID: "file", OwnerID: "owner", Size: chunkSize + 1},
		grant:    Grant{ExpiresAt: time.Now().Add(time.Minute)},
		lease:    3 * time.Second, content: strings.Repeat("x", chunkSize+1),
	}
	s := Service{Repository: f, Authority: f, Source: f, Objects: f}
	actor := Actor{SubjectID: "owner", SessionID: "session", Token: "token"}
	sent := 0
	err := s.Download(context.Background(), actor, "file", func(context.Context, Document) error {
		return nil
	}, func(_ context.Context, data []byte) error {
		sent += len(data)
		f.iamErr = ErrDenied
		return nil
	})
	if !errors.Is(err, ErrDenied) || sent != chunkSize {
		t.Fatalf("after revocation: sent=%d, error=%v", sent, err)
	}
}

func TestDownloadRejectsSameSizeCorruption(t *testing.T) {
	f := &fixture{
		document: Document{ID: "file", OwnerID: "owner", Size: 3, SHA256: sha256.Sum256([]byte("PDF"))},
		grant:    Grant{ExpiresAt: time.Now().Add(time.Minute)},
		content:  "BAD",
	}
	s := Service{Repository: f, Authority: f, Source: f, Objects: f}
	actor := Actor{SubjectID: "owner", SessionID: "session", Token: "token"}
	err := s.Download(context.Background(), actor, "file", func(context.Context, Document) error {
		return nil
	}, func(context.Context, []byte) error {
		t.Fatal("corrupted final chunk was sent")
		return nil
	})
	if !errors.Is(err, ErrChecksum) {
		t.Fatalf("expected checksum mismatch, got %v", err)
	}
}
