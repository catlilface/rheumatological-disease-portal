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
	checks   int
}

func (f *fixture) Lookup(context.Context, string, string) (Document, Grant, error) {
	return f.document, f.grant, nil
}
func (f *fixture) Check(context.Context, Actor, Document, string) (time.Time, error) {
	f.checks++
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

func TestDownloadRenewalWithGrantDeadline(t *testing.T) {
	content := strings.Repeat("x", 2*chunkSize+1)
	for _, tc := range []struct {
		name              string
		lease, grant      time.Duration
		extendAfterChunk  int
		waitForGrantCheck bool
		wantChecks        int
	}{
		{"fixed grant ends before IAM lease", maxDecisionTTL, 3 * time.Second, 0, false, 1},
		{"replacement grant extends access", 3 * time.Second, time.Minute, 1, false, 4},
		{"grant-bound transfer sees extension", maxDecisionTTL, 600 * time.Millisecond, 1, true, 2},
		{"unchanged short grant is not rechecked every chunk", maxDecisionTTL, 600 * time.Millisecond, 0, true, 2},
		{"grant extended after an unchanged recheck", maxDecisionTTL, 800 * time.Millisecond, 2, true, 3},
	} {
		t.Run(tc.name, func(t *testing.T) {
			f := &fixture{
				document: Document{ID: "file", OwnerID: "owner", Size: int64(len(content)), SHA256: sha256.Sum256([]byte(content))},
				grant:    Grant{ExpiresAt: time.Now().Add(tc.grant)},
				lease:    tc.lease,
				content:  content,
			}
			s := Service{Repository: f, Authority: f, Source: f, Objects: f}
			actor := Actor{SubjectID: "owner", SessionID: "session", Token: "token"}
			sent := 0
			err := s.Download(context.Background(), actor, "file", func(context.Context, Document) error {
				return nil
			}, func(_ context.Context, data []byte) error {
				sent += len(data)
				chunk := sent / chunkSize
				if tc.waitForGrantCheck && sent%chunkSize == 0 && (chunk == 1 || chunk == tc.extendAfterChunk) {
					time.Sleep(time.Until(grantRecheckAt(f.grant.ExpiresAt)) + 20*time.Millisecond)
				}
				if sent == tc.extendAfterChunk*chunkSize {
					f.grant.ExpiresAt = f.grant.ExpiresAt.Add(time.Minute)
				}
				return nil
			})
			if err != nil || sent != len(content) || f.checks != tc.wantChecks {
				t.Fatalf("sent=%d checks=%d error=%v", sent, f.checks, err)
			}
		})
	}
}

func TestDownloadRejectsTrailingBytes(t *testing.T) {
	for _, prefix := range []string{"PDF", ""} {
		t.Run("prefix "+prefix, func(t *testing.T) {
			f := &fixture{
				document: Document{ID: "file", OwnerID: "owner", Size: int64(len(prefix)), SHA256: sha256.Sum256([]byte(prefix))},
				grant:    Grant{ExpiresAt: time.Now().Add(time.Minute)},
				content:  prefix + "extra",
			}
			s := Service{Repository: f, Authority: f, Source: f, Objects: f}
			actor := Actor{SubjectID: "owner", SessionID: "session", Token: "token"}
			err := s.Download(context.Background(), actor, "file", func(context.Context, Document) error {
				return nil
			}, func(context.Context, []byte) error {
				t.Fatal("final chunk was sent before confirming EOF")
				return nil
			})
			if !errors.Is(err, ErrObjectSize) {
				t.Fatalf("expected size mismatch, got %v", err)
			}
		})
	}
}
