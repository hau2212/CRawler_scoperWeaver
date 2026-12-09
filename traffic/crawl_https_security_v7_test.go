package traffic

import (
	"net/http"
	"testing"
)

func TestCrawlHTTPSSecurityGateV7(t *testing.T) {

	tr := &Traffic{}

	t.Run("unexpected_connect_header", func(t *testing.T) {
		t.Setenv("ARTEX_CRAWL_REQUIRE_CONNECT_PROOF", "0")

		req, err := http.NewRequest(
			"GET",
			"https://app.example.test/api/profile",
			nil,
		)
		if err != nil {
			t.Fatal(err)
		}

		req.Header.Set(crawlConnectHeader, "invalid-proof")

		ok, _ := tr.authenticateCrawlHTTPSRequest(nil, req)

		if ok {
			t.Fatal("CONNECT proof accepted in HTTPS request")
		}

		if req.Header.Get(crawlConnectHeader) != "" {
			t.Fatal("CONNECT proof header was not removed")
		}

		t.Log("PASS: Unexpected CONNECT header rejected")
	})

	t.Run("unbound_https_rejected", func(t *testing.T) {
		t.Setenv("ARTEX_CRAWL_REQUIRE_CONNECT_PROOF", "1")

		req, err := http.NewRequest(
			"GET",
			"https://app.example.test/api/profile",
			nil,
		)
		if err != nil {
			t.Fatal(err)
		}

		ok, _ := tr.authenticateCrawlHTTPSRequest(nil, req)

		if ok {
			t.Fatal("Unbound HTTPS accepted")
		}

		t.Log("PASS: Unbound HTTPS rejected")
	})

	t.Run("legacy_mode_preserved", func(t *testing.T) {
		t.Setenv("ARTEX_CRAWL_REQUIRE_CONNECT_PROOF", "0")

		req, err := http.NewRequest(
			"GET",
			"https://app.example.test/api/profile",
			nil,
		)
		if err != nil {
			t.Fatal(err)
		}

		ok, err := tr.authenticateCrawlHTTPSRequest(nil, req)

		if !ok || err != nil {
			t.Fatalf("Legacy HTTPS failed: %v", err)
		}

		if authenticatedCrawlOwner(req) != nil {
			t.Fatal("Unsigned traffic acquired ownership")
		}

		t.Log("PASS: Legacy compatibility preserved")
	})
}
