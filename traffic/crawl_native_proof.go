package traffic

import (
	"bytes"
	"context"
	"errors"
	"github.com/Autumn-27/artex/internal/crawlscope"
	mproxy "github.com/lqqyt2423/go-mitmproxy/proxy"
	"io"
	"net/http"
	"os"
	"strings"
	"time"

	"github.com/Autumn-27/artex/internal/crawlproof"
)

// CrawlProofIdentity is resolved only from operator-side session registration.
// Never construct it from agent tool input or untrusted HTTP tags.
type CrawlProofIdentity struct {
	ProjectID, TaskID, SessionID, AccountTag, RoleTag string
	ProxyPort                                         int
	TargetOrigin                                      string
}

type CrawlProofResolver func(sessionID, origin string) (CrawlProofIdentity, []byte, error)

type crawlProofContextKey struct{}

func authenticatedCrawlOwner(r *http.Request) *crawlOwnership {
	if r == nil {
		return nil
	}
	o, _ := r.Context().Value(crawlProofContextKey{}).(*crawlOwnership)
	return o
}

// stripCrawlHeader handles case variants and duplicate fields. No proof is
// written to the raw capture or sent to a target on the top-level HTTP path.
func stripCrawlHeader(h http.Header, name string) (string, int) {
	value, count := "", 0
	for k, vs := range h {
		if strings.EqualFold(k, name) {
			if len(vs) == 0 {
				count++
			}
			for _, v := range vs {
				count++
				value = v
			}
			delete(h, k)
		}
	}
	return value, count
}

// crawlUpgradeAllowed admits a request without Upgrade, or a bodiless
// WebSocket handshake (GET) on the managed HTTPS path, where go-mitmproxy
// relays it after this hook (attacker.handleWSS). Plain-HTTP WebSocket and
// any other upgrade stay rejected: the HTTP path has no relay for them.
func crawlUpgradeAllowed(req *http.Request, scheme string) bool {
	upgrade := req.Header.Values("Upgrade")
	if len(upgrade) == 0 {
		return true
	}
	return scheme == "https" &&
		len(upgrade) == 1 &&
		strings.EqualFold(upgrade[0], "websocket") &&
		req.Method == http.MethodGet &&
		req.ContentLength == 0 &&
		len(req.TransferEncoding) == 0
}

// SetCrawlProofResolver must be called before Start. Nil keeps signed ingress
// disabled. Unsigned legacy traffic stays unowned. One verifier per recorder.
func (t *Traffic) SetCrawlProofResolver(resolve CrawlProofResolver) {
	t.crawlProofResolver = resolve
}

// authenticateCrawlRequest is invoked by go-mitmproxy entry.ServeHTTP before
// it creates the flow or dials the target. Reject signed requests on any
// unsupported transport; the library supplies the 407 response on false.
func (t *Traffic) authenticateCrawlRequest(w http.ResponseWriter, req *http.Request) (bool, error) {
	if req.Method == http.MethodConnect {
		return t.authenticateCrawlConnect(req)
	}

	if _, n := stripCrawlHeader(req.Header, crawlConnectHeader); n != 0 {
		return false, errors.New("unexpected CONNECT proof")
	}

	return t.authenticateCrawlTransport(w, req, "http")
}

func (t *Traffic) authenticateCrawlHTTPSRequest(w http.ResponseWriter, req *http.Request) (bool, error) {
	if _, n := stripCrawlHeader(req.Header, crawlConnectHeader); n != 0 {
		stripCrawlHeader(req.Header, crawlproof.Header)
		return false, errors.New("unexpected HTTPS CONNECT proof")
	}

	if os.Getenv("ARTEX_CRAWL_REQUIRE_CONNECT_PROOF") == "1" {
		conn := mproxy.RequestConnContext(req)

		if conn == nil ||
			conn.ManagedSessionID == "" ||
			conn.ManagedOrigin == "" {
			stripCrawlHeader(req.Header, crawlproof.Header)
			return false, errors.New("managed HTTPS connection required")
		}
	}

	return t.authenticateCrawlTransport(w, req, "https")
}

func (t *Traffic) authenticateCrawlTransport(_ http.ResponseWriter, req *http.Request, scheme string) (bool, error) {
	bad := errors.New("invalid managed crawl authentication")
	proof, n := stripCrawlHeader(req.Header, crawlproof.Header)
	if n == 0 {
		if scheme == "https" {
			conn := mproxy.RequestConnContext(req)
			if conn != nil && conn.ManagedSessionID != "" {
				return false, bad
			}
		}
		return true, nil
	}
	if n != 1 || t.crawlProofResolver == nil || t.upstream.Load() != nil || req.URL == nil || !req.URL.IsAbs() || req.URL.Scheme != scheme || req.URL.User != nil || req.URL.Opaque != "" || req.URL.Fragment != "" || req.Host != req.URL.Host || req.Method == http.MethodConnect || !crawlUpgradeAllowed(req, scheme) || len(req.Trailer) != 0 || req.ContentLength > crawlproof.MaxBody {
		return false, bad
	}
	// Reject streaming uploads before verification. Read the exact body bytes
	// and restore the reader so the native proxy receives the same payload.
	if len(req.TransferEncoding) != 0 || req.ContentLength < 0 {
		return false, bad
	}
	var body []byte
	if req.Body != nil {
		var err error
		body, err = io.ReadAll(io.LimitReader(req.Body, crawlproof.MaxBody+1))
		_ = req.Body.Close()
		if err != nil || len(body) > crawlproof.MaxBody || int64(len(body)) != req.ContentLength || len(req.Trailer) != 0 {
			return false, bad
		}
		req.Body = io.NopCloser(bytes.NewReader(body))
	} else if req.ContentLength != 0 {
		return false, bad
	}
	origin, originErr := crawlscope.CanonicalOrigin(
		req.URL.Scheme + "://" + req.URL.Host,
	)

	if originErr != nil {
		return false, bad
	}
	var owner *crawlOwnership
	session, err := t.crawlProofVerifier.Verify(proof, crawlproof.Request{Method: req.Method, Origin: origin, URI: req.URL.RequestURI(), Body: body}, time.Now(), func(id string, r crawlproof.Request) ([]byte, error) {
		identity, key, err := t.crawlProofResolver(id, r.Origin)
		if err != nil || identity.SessionID != id {
			return nil, bad
		}

		// Bind decrypted HTTPS requests to the authenticated connection.
		if scheme == "https" {
			conn := mproxy.RequestConnContext(req)

			if conn != nil && conn.ManagedSessionID != "" {
				if conn.ManagedSessionID != id ||
					conn.ManagedOrigin != r.Origin {
					return nil, bad
				}
			}
		}

		// Enforce project-specific request permissions.
		if os.Getenv("ARTEX_CRAWL_PROJECT_SCOPE_ENABLED") == "1" &&
			t.crawlRequestPolicy == nil {
			return nil, bad
		}

		// Extended methods require an explicit runtime policy.
		path := strings.SplitN(r.URI, "?", 2)[0]

		legacyOperation := r.Method == "GET" ||
			(r.Method == "POST" &&
				(path == "/login" || path == "/logout"))

		if !legacyOperation && t.crawlRequestPolicy == nil {
			return nil, bad
		}

		if t.crawlRequestPolicy != nil {
			if err := t.crawlRequestPolicy(
				identity,
				r.Method,
				r.Origin,
				r.URI,
			); err != nil {
				return nil, bad
			}
		}

		candidate := crawlOwnership(identity)
		if err := candidate.validate(req.URL); err != nil {
			return nil, bad
		}
		owner = &candidate
		return key, nil
	})
	if err != nil || owner == nil || owner.SessionID != session {
		return false, bad
	}
	// Tags are regenerated from the trusted registration, not the request.
	for _, name := range []string{"X-Account-Tag", "X-Role-Tag", replayNonceHeader} {
		stripCrawlHeader(req.Header, name)
	}
	req.Header.Set("X-Account-Tag", owner.AccountTag)
	req.Header.Set("X-Role-Tag", owner.RoleTag)
	*req = *req.WithContext(context.WithValue(req.Context(), crawlProofContextKey{}, owner))
	return true, nil
}
