package traffic

import (
	"bytes"
	"fmt"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
)

func TestCrawlDynamicOperationsV7(t *testing.T) {
	t.Setenv("ARTEX_CRAWL_PROJECT_SCOPE_ENABLED", "1")

	origin := "http://app.example.test"

	root, err := filepath.Abs("../../crawler-poc")
	if err != nil {
		t.Fatal(err)
	}

	python := filepath.Join(root, ".venv/bin/python")

	tr := &Traffic{}

	tr.SetCrawlProofResolver(
		func(id, target string) (CrawlProofIdentity, []byte, error) {
			if id != "session-a" || target != origin {
				return CrawlProofIdentity{}, nil, fmt.Errorf("identity rejected")
			}

			return CrawlProofIdentity{
				ProjectID:    "project-a",
				TaskID:       "13",
				SessionID:    id,
				AccountTag:   "admin01",
				RoleTag:      "admin",
				ProxyPort:    8100,
				TargetOrigin: origin,
			}, make([]byte, 32), nil
		},
	)

	policy := func(
		identity CrawlProofIdentity,
		method, target, uri string,
	) error {
		if identity.ProjectID != "project-a" || target != origin {
			return fmt.Errorf("scope rejected")
		}

		if method == "GET" || method == "HEAD" {
			return nil
		}

		if method == "POST" &&
			strings.SplitN(uri, "?", 2)[0] == "/api/auth/signin" {
			return nil
		}

		return fmt.Errorf("operation rejected")
	}

	cases := []struct {
		name     string
		method   string
		uri      string
		body     string
		callback bool
		allowed  bool
	}{
		{"get", "GET", "/api/profile", "", true, true},
		{"head", "HEAD", "/api/profile", "", true, true},
		{"dynamic_post", "POST", "/api/auth/signin", "user=test", true, true},
		{"dynamic_post_query", "POST", "/api/auth/signin?lang=en", "user=test", true, true},
		{"forbidden_post", "POST", "/api/profile/update", "", true, false},
		{"legacy_path_denied", "POST", "/login", "", true, false},
		{"missing_callback_head", "HEAD", "/api/profile", "", false, false},
		{"missing_callback_post", "POST", "/api/auth/signin", "", false, false},
		{"missing_callback_get", "GET", "/api/profile", "", false, false},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {

			if tc.callback {
				tr.SetCrawlRequestPolicy(policy)
			} else {
				tr.SetCrawlRequestPolicy(nil)
			}

			script := `
import sys
from crawl_attestation import sign
print(sign(bytes(32), "session-a", sys.argv[1],
           sys.argv[2], sys.argv[3], sys.argv[4].encode()))
`

			cmd := exec.Command(
				python, "-c", script,
				tc.method, origin, tc.uri, tc.body,
			)

			cmd.Env = append(
				os.Environ(),
				"PYTHONPATH="+filepath.Join(root, "proxy"),
			)

			output, err := cmd.CombinedOutput()
			if err != nil {
				t.Fatalf("signer failed: %v %s", err, output)
			}

			req, err := http.NewRequest(
				tc.method,
				origin+tc.uri,
				bytes.NewReader([]byte(tc.body)),
			)
			if err != nil {
				t.Fatal(err)
			}

			req.Header.Set(
				"X-Artex-Crawl-Proof",
				strings.TrimSpace(string(output)),
			)

			allowed, err := tr.authenticateCrawlRequest(nil, req)

			if allowed != tc.allowed {
				t.Fatalf("allowed=%v expected=%v err=%v",
					allowed, tc.allowed, err)
			}

			if allowed && authenticatedCrawlOwner(req) == nil {
				t.Fatal("verified ownership missing")
			}

			t.Logf("PASS: %s allowed=%v", tc.name, allowed)
		})
	}
}
