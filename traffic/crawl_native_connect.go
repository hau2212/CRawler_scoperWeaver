package traffic

import (
	"errors"
	"net"
	"net/http"
	"os"
	"time"

	"github.com/Autumn-27/artex/internal/crawlproof"
	"github.com/Autumn-27/artex/internal/crawlscope"
	mproxy "github.com/lqqyt2423/go-mitmproxy/proxy"
)

const crawlConnectHeader = "X-Artex-Crawl-Connect-Proof"

func (t *Traffic) authenticateCrawlConnect(
	req *http.Request,
) (bool, error) {

	bad := errors.New("invalid managed CONNECT authentication")

	proof, n := stripCrawlHeader(
		req.Header, crawlConnectHeader,
	)

	_, requestProofCount := stripCrawlHeader(
		req.Header, crawlproof.Header,
	)

	if requestProofCount != 0 {
		return false, bad
	}

	if n == 0 {
		if os.Getenv("ARTEX_CRAWL_REQUIRE_CONNECT_PROOF") == "1" {
			return false, bad
		}
		return true, nil
	}

	if n != 1 ||
		t.crawlProofResolver == nil ||
		t.upstream.Load() != nil ||
		req.Method != http.MethodConnect ||
		req.URL == nil ||
		req.URL.Host != req.Host ||
		req.URL.User != nil ||
		req.URL.Path != "" ||
		req.URL.RawQuery != "" ||
		req.ContentLength != 0 ||
		len(req.TransferEncoding) != 0 {
		return false, bad
	}

	if _, _, err := net.SplitHostPort(req.Host); err != nil {
		return false, bad
	}

	origin, err := crawlscope.CanonicalOrigin(
		"https://" + req.Host,
	)

	if err != nil {
		return false, bad
	}

	conn := mproxy.RequestConnContext(req)

	if conn == nil || conn.ManagedSessionID != "" {
		return false, bad
	}

	session, err := t.verifyCrawlConnectProof(proof, origin)

	if err != nil || session == "" {
		return false, bad
	}

	conn.ManagedSessionID = session
	conn.ManagedOrigin = origin

	return true, nil
}

func (t *Traffic) verifyCrawlConnectProof(
	proof string,
	origin string,
) (string, error) {

	bad := errors.New("invalid CONNECT proof")

	if t.crawlProofResolver == nil {
		return "", bad
	}

	return t.crawlProofVerifier.Verify(
		proof,
		crawlproof.Request{
			Method: "CONNECT",
			Origin: origin,
			URI:    "/",
		},
		time.Now(),
		func(id string, r crawlproof.Request) ([]byte, error) {
			identity, key, err :=
				t.crawlProofResolver(id, r.Origin)

			if err != nil ||
				identity.SessionID != id ||
				identity.TargetOrigin != r.Origin {
				return nil, bad
			}

			return key, nil
		},
	)
}
