package traffic

import (
	"crypto/hmac"
	"crypto/sha256"
	"crypto/tls"
	"crypto/x509"
	"encoding/hex"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/Autumn-27/artex/internal/crawlproof"
	mproxy "github.com/lqqyt2423/go-mitmproxy/proxy"
)

func TestCrawlHTTPSPolicyV7(t *testing.T) {

	t.Setenv("ARTEX_CRAWL_REQUIRE_CONNECT_PROOF", "1")
	t.Setenv("ARTEX_CRAWL_PROJECT_SCOPE_ENABLED", "1")

	var hits atomic.Int32
	var verified atomic.Int32

	cert, err := tls.LoadX509KeyPair(
		"testdata/tls/localhost.crt",
		"testdata/tls/localhost.key",
	)
	if err != nil {
		t.Fatal(err)
	}

	target := httptest.NewUnstartedServer(
		http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			hits.Add(1)

			if r.Header.Get(crawlproof.Header) != "" ||
				r.Header.Get(crawlConnectHeader) != "" {
				t.Error("Internal proof header leaked to target")
			}

			if r.Header.Get("X-Account-Tag") != "admin01" ||
				r.Header.Get("X-Role-Tag") != "admin" {
				t.Error("Incorrect account or role")
			}

			w.WriteHeader(http.StatusOK)
			w.Write([]byte("HTTPS LAB OK"))
		}),
	)

	target.TLS = &tls.Config{
		Certificates: []tls.Certificate{cert},
	}

	target.StartTLS()
	defer target.Close()

	origin := strings.Replace(
		target.URL, "127.0.0.1", "localhost", 1,
	)

	key := make([]byte, 32)

	tr := &Traffic{}

	tr.SetCrawlRequestPolicy(
		func(identity CrawlProofIdentity,
			method, requestOrigin, uri string) error {

			if identity.ProjectID != "https_lab" ||
				requestOrigin != origin ||
				method != "GET" ||
				uri != "/api/profile" {
				return fmt.Errorf("request outside project policy")
			}

			return nil
		},
	)

	tr.SetCrawlProofResolver(
		func(id, requestedOrigin string) (
			CrawlProofIdentity, []byte, error,
		) {
			if id != "session-a" || requestedOrigin != origin {
				return CrawlProofIdentity{}, nil,
					fmt.Errorf("invalid session or origin")
			}

			return CrawlProofIdentity{
				ProjectID:    "https_lab",
				TaskID:       "13",
				SessionID:    id,
				AccountTag:   "admin01",
				RoleTag:      "admin",
				ProxyPort:    8100,
				TargetOrigin: origin,
			}, key, nil
		},
	)

	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}

	addr := listener.Addr().String()
	listener.Close()

	proxy, err := mproxy.NewProxy(&mproxy.Options{
		Addr:        addr,
		SslInsecure: false,
		CaRootPath:  t.TempDir(),
	})

	if err != nil {
		t.Fatal(err)
	}

	proxy.SetAuthProxy(tr.authenticateCrawlRequest)

	proxy.SetAuthHTTPSRequest(
		func(w http.ResponseWriter, r *http.Request) (bool, error) {
			ok, err := tr.authenticateCrawlHTTPSRequest(w, r)

			if ok && err == nil {
				owner := authenticatedCrawlOwner(r)

				if owner != nil &&
					owner.SessionID == "session-a" &&
					owner.AccountTag == "admin01" &&
					owner.RoleTag == "admin" {
					verified.Add(1)
				}
			}

			return ok, err
		},
	)

	proxy.SetShouldInterceptRule(
		func(r *http.Request) bool {
			return true
		},
	)

	go proxy.Start()
	defer proxy.Close()

	ready := false

	for i := 0; i < 50; i++ {
		c, err := net.DialTimeout(
			"tcp", addr, 100*time.Millisecond,
		)

		if err == nil {
			c.Close()
			ready = true
			break
		}

		time.Sleep(100 * time.Millisecond)
	}

	if !ready {
		t.Fatal("Native proxy failed to start")
	}

	proxyURL, err := url.Parse("http://" + addr)
	if err != nil {
		t.Fatal(err)
	}

	roots := x509.NewCertPool()
	ca := proxy.GetCertificate()
	roots.AddCert(&ca)

	makeProof := func(method, uri string, nonce int) string {
		stamp := fmt.Sprint(time.Now().Unix())
		n := fmt.Sprintf("%032x", nonce)
		digest := sha256.Sum256(nil)

		msg := strings.Join([]string{
			"ARTEX-CRAWL-V1",
			"session-a",
			stamp,
			n,
			method,
			origin,
			uri,
			hex.EncodeToString(digest[:]),
		}, "\n")

		mac := hmac.New(sha256.New, key)
		mac.Write([]byte(msg))

		return strings.Join([]string{
			"v1", "session-a", stamp, n,
			hex.EncodeToString(mac.Sum(nil)),
		}, ".")
	}

	cases := []struct {
		name         string
		connectProof string
		requestProof string
		status       int
	}{
		{
			"reject_missing_connect_proof",
			"", "", 0,
		},
		{
			"reject_missing_request_proof",
			makeProof("CONNECT", "/", 1),
			"", 403,
		},
		{
			"reject_signed_request_by_policy",
			makeProof("CONNECT", "/", 10),
			makeProof("GET", "/api/profile", 11),
			403,
		},
		{
			"valid_managed_https",
			makeProof("CONNECT", "/", 2),
			makeProof("GET", "/api/profile", 3),
			200,
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			beforePolicy := tr.crawlRequestPolicy

			if tc.name == "reject_signed_request_by_policy" {
				tr.SetCrawlRequestPolicy(
					func(identity CrawlProofIdentity,
						method, origin, uri string) error {
						return fmt.Errorf("policy denied")
					},
				)
			}

			defer tr.SetCrawlRequestPolicy(beforePolicy)

			headers := make(http.Header)

			if tc.connectProof != "" {
				headers.Set(crawlConnectHeader, tc.connectProof)
			}

			transport := &http.Transport{
				Proxy:              http.ProxyURL(proxyURL),
				ProxyConnectHeader: headers,
				TLSClientConfig: &tls.Config{
					RootCAs: roots,
				},
			}

			defer transport.CloseIdleConnections()

			client := &http.Client{
				Transport: transport,
				Timeout:   10 * time.Second,
			}

			req, err := http.NewRequest(
				"GET", origin+"/api/profile", nil,
			)

			if err != nil {
				t.Fatal(err)
			}

			if tc.requestProof != "" {
				req.Header.Set(
					crawlproof.Header, tc.requestProof,
				)
			}

			resp, err := client.Do(req)

			if tc.status == 0 {
				if err == nil {
					resp.Body.Close()
					t.Fatal("Unauthorized CONNECT accepted")
				}
				return
			}

			if err != nil {
				t.Fatal(err)
			}

			defer resp.Body.Close()
			body, err := io.ReadAll(resp.Body)
			if err != nil {
				t.Fatal(err)
			}

			if resp.StatusCode != tc.status {
				t.Fatalf(
					"expected=%d actual=%d body=%s",
					tc.status, resp.StatusCode, body,
				)
			}

			t.Logf("HTTP status: %d", resp.StatusCode)
		})
	}

	if hits.Load() != 1 {
		t.Fatalf("Unexpected target requests: %d", hits.Load())
	}

	if verified.Load() != 1 {
		t.Fatalf("Unexpected verified requests: %d", verified.Load())
	}

	t.Log("PASS: Managed HTTPS network verification")
}
