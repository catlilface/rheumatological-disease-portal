package documents

import (
	"bytes"
	"context"
	"crypto/sha256"
	"errors"
	"io"
	"strings"
	"time"
)

const (
	maxDecisionTTL       = 5 * time.Second
	renewBefore          = 4 * time.Second
	grantRecheckInterval = time.Second
	chunkSize            = 64 * 1024
)

var (
	ErrObjectSize  = errors.New("document size mismatch")
	ErrChecksum    = errors.New("document checksum mismatch")
	ErrDenied      = errors.New("document unavailable")
	ErrUnavailable = errors.New("authorization unavailable")
)

type Actor struct {
	SubjectID string
	SessionID string
	Token     string
}

type Document struct {
	Doctor                                                bool
	ID, OwnerID, ObjectKey, ResultID, Filename, MediaType string
	ResultVersion                                         uint64
	ReportID                                              string
	CreatedAt, AccessExpiresAt                            time.Time
	Size                                                  int64
	SHA256                                                [sha256.Size]byte
}

type Grant struct {
	ExpiresAt time.Time
	Revoked   bool
}

type Repository interface {
	Lookup(ctx context.Context, documentID, subjectID string) (Document, Grant, error)
}

type Authority interface {
	Check(ctx context.Context, actor Actor, document Document, action string) (time.Time, error)
}

type Source interface {
	Available(ctx context.Context, actor Actor, resultID string, version uint64) (bool, error)
}

type Objects interface {
	Open(ctx context.Context, key string) (io.ReadCloser, error)
}

type Service struct {
	Repository   Repository
	Authority    Authority
	Source       Source
	ReportSource Source
	Objects      Objects
}

func (s Service) authorize(ctx context.Context, actor Actor, id, action string, previous time.Time) (Document, time.Time, error) {
	if actor.SubjectID == "" || actor.SessionID == "" || actor.Token == "" || id == "" {
		return Document{}, time.Time{}, ErrDenied
	}
	limit := time.Now().Add(maxDecisionTTL)
	deadline := limit
	if !previous.IsZero() && previous.Before(deadline) {
		deadline = previous
	}
	checkCtx, cancel := context.WithDeadline(ctx, deadline)
	defer cancel()
	document, grant, err := s.Repository.Lookup(checkCtx, id, actor.SubjectID)
	if err != nil && !errors.Is(err, ErrDenied) {
		return Document{}, time.Time{}, ErrUnavailable
	}
	if errors.Is(err, ErrDenied) {
		document = Document{ID: id}
	}
	accessResource := document
	if document.ID != id || grant.Revoked || !time.Now().Before(grant.ExpiresAt) {
		accessResource.OwnerID = ""
	}
	decision, err := s.Authority.Check(checkCtx, actor, accessResource, action)
	if err != nil {
		if errors.Is(err, ErrDenied) {
			return Document{}, time.Time{}, ErrDenied
		}
		return Document{}, time.Time{}, ErrUnavailable
	}
	leaseExpiry := earlierDeadline(decision, limit)
	expiry := earlierDeadline(leaseExpiry, grant.ExpiresAt)
	if document.ID != id || document.OwnerID != actor.SubjectID || grant.Revoked || !time.Now().Before(expiry) {
		return Document{}, time.Time{}, ErrDenied
	}
	available := document.Doctor && document.ResultID == "" && document.ResultVersion == 0
	if !available {
		source := s.Source
		if s.ReportSource != nil && strings.HasPrefix(document.ObjectKey, "report/") {
			source = s.ReportSource
		}
		available, err = source.Available(checkCtx, actor, document.ResultID, document.ResultVersion)
	}
	if err != nil || checkCtx.Err() != nil {
		return Document{}, time.Time{}, ErrUnavailable
	}
	if !available || !time.Now().Before(expiry) {
		return Document{}, time.Time{}, ErrDenied
	}
	document.AccessExpiresAt = grant.ExpiresAt
	return document, leaseExpiry, nil
}

func earlierDeadline(a, b time.Time) time.Time {
	if b.Before(a) {
		return b
	}
	return a
}

func grantRecheckAt(expiry time.Time) time.Time {
	return expiry.Add(-min(renewBefore, time.Until(expiry)/2))
}

func (s Service) Metadata(ctx context.Context, actor Actor, id string) (Document, error) {
	document, _, err := s.authorize(ctx, actor, id, "getFile", time.Time{})
	return document, err
}

// Download hands each frame a context bounded by its current authorization.
func (s Service) Download(ctx context.Context, actor Actor, id string, metadata func(context.Context, Document) error, send func(context.Context, []byte) error) error {
	document, leaseExpiry, err := s.authorize(ctx, actor, id, "downloadFile", time.Time{})
	if err != nil {
		return err
	}
	if document.Size < 0 {
		return ErrUnavailable
	}
	expiry := earlierDeadline(leaseExpiry, document.AccessExpiresAt)
	objectCtx, cancelObject := context.WithCancel(ctx)
	defer cancelObject()
	openingDeadline := time.AfterFunc(time.Until(expiry), cancelObject)
	body, err := s.Objects.Open(objectCtx, document.ObjectKey)
	openedInTime := openingDeadline.Stop()
	if err != nil {
		return err
	}
	defer body.Close()
	if !openedInTime || !time.Now().Before(expiry) {
		return ErrUnavailable
	}
	frameCtx, cancel := context.WithDeadline(ctx, expiry)
	err = metadata(frameCtx, document)
	cancel()
	if err != nil {
		return err
	}

	digest := sha256.New()
	buffer := make([]byte, chunkSize)
	nextGrantCheck := grantRecheckAt(document.AccessExpiresAt)
	for remaining := document.Size; ; {
		if !time.Now().Before(expiry) {
			return ErrUnavailable
		}
		leaseBound := leaseExpiry.Before(document.AccessExpiresAt)
		if (leaseBound && time.Until(leaseExpiry) <= renewBefore) ||
			(!leaseBound && !time.Now().Before(nextGrantCheck)) {
			current, renewed, err := s.authorize(ctx, actor, id, "downloadFile", expiry)
			if err != nil {
				return err
			}
			if current.AccessExpiresAt.Equal(document.AccessExpiresAt) {
				nextGrantCheck = earlierDeadline(time.Now().Add(grantRecheckInterval), grantRecheckAt(current.AccessExpiresAt))
			} else {
				nextGrantCheck = grantRecheckAt(current.AccessExpiresAt)
			}
			document.AccessExpiresAt = current.AccessExpiresAt
			if current != document {
				return ErrDenied
			}
			leaseExpiry = renewed
			expiry = earlierDeadline(leaseExpiry, document.AccessExpiresAt)
		}
		readCtx, cancelRead := context.WithDeadline(ctx, expiry)
		stopRead := context.AfterFunc(readCtx, func() { _ = body.Close() })
		var n int
		var err error
		if remaining > 0 {
			n, err = body.Read(buffer[:min(int64(len(buffer)), remaining)])
		}
		if int64(n) == remaining && err == nil {
			var extra [1]byte
			_, err = io.ReadFull(body, extra[:])
			if err == nil {
				err = ErrObjectSize
			}
		}
		stopRead()
		cancelRead()
		if ctx.Err() != nil {
			return ctx.Err()
		}
		if !time.Now().Before(expiry) {
			return ErrUnavailable
		}
		if n == 0 && remaining > 0 {
			if err == nil || errors.Is(err, io.EOF) {
				return io.ErrUnexpectedEOF
			}
			return err
		}
		remaining -= int64(n)
		if err != nil && !(errors.Is(err, io.EOF) && remaining == 0) {
			if errors.Is(err, io.EOF) {
				return io.ErrUnexpectedEOF
			}
			return err
		}
		digest.Write(buffer[:n])
		if remaining == 0 && !bytes.Equal(digest.Sum(nil), document.SHA256[:]) {
			return ErrChecksum
		}
		if n == 0 {
			return nil
		}
		frameCtx, cancel := context.WithDeadline(ctx, expiry)
		sendErr := send(frameCtx, buffer[:n:n])
		cancel()
		if sendErr != nil {
			return sendErr
		}
		if remaining == 0 {
			return nil
		}
	}
}
