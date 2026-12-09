package traffic

import (
	"context"
	"net/url"
)

type crawlEvidenceScopeKey struct{}

// WithCrawlEvidenceScope is for trusted server code. Nil identity explicitly
// means legacy-only. A missing context value is reserved for existing operator
// paths; those paths require a separate access audit.
func WithCrawlEvidenceScope(ctx context.Context, identity *CrawlProofIdentity) (context.Context, error) {
	o := crawlOwnership{}
	if identity != nil {
		o = crawlOwnership(*identity)
		u, err := url.Parse(o.TargetOrigin)
		if err != nil || o.validate(u) != nil {
			return nil, errCrawlReadDenied
		}
	}
	return context.WithValue(ctx, crawlEvidenceScopeKey{}, o), nil
}

func crawlEvidenceScope(ctx context.Context) *crawlOwnership {
	if o, ok := ctx.Value(crawlEvidenceScopeKey{}).(crawlOwnership); ok {
		return &o
	}
	return nil
}

// CheckCrawlEvidence preflights every ID before calling the evidence store.
// ReadEvidence repeats the check under the same lock as actual body copying.
func (t *Traffic) CheckCrawlEvidence(ctx context.Context, ids []string) error {
	if t == nil || t.db == nil {
		return errCrawlReadDenied
	}
	scope := crawlEvidenceScope(ctx)
	if scope == nil {
		return errCrawlReadDenied
	}
	t.wmu.Lock()
	defer t.wmu.Unlock()
	return t.checkEvidenceIDs(ctx, scope, ids)
}

func (t *Traffic) checkEvidenceIDs(ctx context.Context, scope *crawlOwnership, ids []string) error {
	for _, id := range ids {
		if err := ctx.Err(); err != nil {
			return err
		}
		if err := t.checkCrawlRead(scope, id, false); err != nil {
			return errCrawlReadDenied
		}
	}
	return nil
}
