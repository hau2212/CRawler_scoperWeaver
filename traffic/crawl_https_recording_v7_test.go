package traffic

import (
	"encoding/json"
	"encoding/pem"
	"os"
	"os/exec"
	"path/filepath"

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
)

func TestCrawlHTTPSRecordingV7(t *testing.T) {

	t.Setenv("ARTEX_CRAWL_REQUIRE_CONNECT_PROOF", "1")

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

	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}

	addr := listener.Addr().String()
	listener.Close()

	tr, err := Open(t.TempDir(), addr)
	if err != nil {
		t.Fatal(err)
	}
	defer tr.Close()

	proxy := tr.proxy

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

	home, err := os.UserHomeDir()
	if err != nil {
		t.Fatal(err)
	}

	poc := filepath.Join(home, "Artex_Crawling", "crawler-poc")
	checker := filepath.Join(home, "artex-build", "crawlscope-check")

	work := t.TempDir()

	if err := os.Chmod(work, 0700); err != nil {
		t.Fatal(err)
	}

	writeJSON := func(path string, value any) {
		raw, err := json.Marshal(value)
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, raw, 0600); err != nil {
			t.Fatal(err)
		}
	}

	reserve, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}

	managedAddr := reserve.Addr().String()
	managedPort := reserve.Addr().(*net.TCPAddr).Port
	reserve.Close()

	configPath := filepath.Join(work, "session-a.json")
	policyPath := filepath.Join(work, "projects.json")
	keyPath := filepath.Join(work, "session-a.key")

	if err := os.WriteFile(keyPath, key, 0600); err != nil {
		t.Fatal(err)
	}

	writeJSON(configPath, map[string]any{
		"project_id":  "https_lab",
		"session_id":  "session-a",
		"target_url":  origin,
		"account_tag": "admin01",
		"role_tag":    "admin",
		"proxy_port":  managedPort,
	})

	writeJSON(policyPath, map[string]any{
		"schema_version": "7.0",
		"defaults": map[string]any{
			"supported_protocols":         []string{"http", "https"},
			"allowed_methods":             []string{"GET", "HEAD"},
			"verify_upstream_tls":         true,
			"enforce_scope":               true,
			"proxy_authentication":        true,
			"crawl_proof":                 true,
			"allow_out_of_scope_redirect": false,
			"allow_destructive_actions":   false,
		},
		"projects": map[string]any{
			"https_lab": map[string]any{
				"enabled":         true,
				"target_url":      origin,
				"allowed_origins": []string{origin},
			},
		},
	})

	ca := proxy.GetCertificate()

	nativeCA := filepath.Join(work, "native-ca.pem")

	if err := os.WriteFile(
		nativeCA,
		pem.EncodeToMemory(&pem.Block{
			Type:  "CERTIFICATE",
			Bytes: ca.Raw,
		}),
		0600,
	); err != nil {
		t.Fatal(err)
	}

	confDir := filepath.Join(work, "mitmproxy")

	logFile, err := os.Create(filepath.Join(work, "managed.log"))
	if err != nil {
		t.Fatal(err)
	}

	defer logFile.Close()

	cmd := exec.Command(
		filepath.Join(poc, ".venv", "bin", "mitmdump"),
		"--mode", "upstream:http://"+addr,
		"--listen-host", "127.0.0.1",
		"--listen-port", fmt.Sprint(managedPort),
		"--set", "confdir="+confDir,
		"--set", "connection_strategy=lazy",
		"--set", "ssl_insecure=false",
		"--set", "ssl_verify_upstream_trusted_ca="+nativeCA,
		"-s", filepath.Join(poc, "proxy", "tag_proxy_v4.py"),
	)

	cmd.Dir = poc

	cmd.Env = append(os.Environ(),
		"CRAWL_CONFIG="+configPath,
		"ARTEX_PROJECT_CONFIG="+policyPath,
		"ARTEX_SCOPE_CHECKER="+checker,
		"ARTEX_CRAWL_PROOF_ENABLED=1",
		"ARTEX_CRAWL_PROXY_AUTH_ENABLED=1",
		"ARTEX_CRAWL_HTTPS_ENABLED=1",
		"PYTHONUNBUFFERED=1",
	)

	cmd.Stdout = logFile
	cmd.Stderr = logFile

	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}

	defer func() {
		_ = cmd.Process.Kill()
		_ = cmd.Wait()
	}()

	defer func() {
		if t.Failed() {
			raw, _ := os.ReadFile(logFile.Name())
			t.Logf("Managed proxy log: %s", raw)
		}
	}()

	managedCA := filepath.Join(
		confDir, "mitmproxy-ca-cert.pem",
	)

	managedReady := false

	for i := 0; i < 100; i++ {
		c, dialErr := net.DialTimeout(
			"tcp", managedAddr, 100*time.Millisecond,
		)

		if dialErr == nil {
			c.Close()
			if _, statErr := os.Stat(managedCA); statErr == nil {
				managedReady = true
				break
			}
		}

		time.Sleep(100 * time.Millisecond)
	}

	if !managedReady {
		t.Fatal("Python managed proxy failed to start")
	}

	identityProxy, err := url.Parse("http://" + managedAddr)
	if err != nil {
		t.Fatal(err)
	}

	identityTransport := &http.Transport{
		Proxy: http.ProxyURL(identityProxy),
	}
	defer identityTransport.CloseIdleConnections()

	identityClient := &http.Client{
		Transport: identityTransport,
		Timeout:   3 * time.Second,
	}

	identityReady := false

	for i := 0; i < 20; i++ {
		resp, err := identityClient.Get(
			"http://artex-session.invalid/identity",
		)

		if err == nil {
			var identity map[string]any

			decodeErr := json.NewDecoder(resp.Body).Decode(&identity)
			resp.Body.Close()

			if resp.StatusCode == 200 &&
				decodeErr == nil &&
				identity["session_id"] == "session-a" &&
				identity["target_url"] == origin &&
				identity["project_id"] == "https_lab" &&
				identity["account_tag"] == "admin01" &&
				identity["role_tag"] == "admin" {
				identityReady = true
				break
			}
		}

		time.Sleep(200 * time.Millisecond)
	}

	if !identityReady {
		t.Fatal("Managed proxy identity verification failed")
	}

	t.Log("PASS: Python managed proxy identity verified")

	caBytes, err := os.ReadFile(managedCA)
	if err != nil {
		t.Fatal(err)
	}

	roots := x509.NewCertPool()

	if !roots.AppendCertsFromPEM(caBytes) {
		t.Fatal("Managed CA invalid")
	}

	mac := hmac.New(sha256.New, key)
	mac.Write([]byte("ARTEX-CRAWL-PROXY-AUTH-V1\nsession-a"))

	password := hex.EncodeToString(mac.Sum(nil))

	cases := []struct {
		name     string
		username string
		password string
		target   string
		allowed  bool
	}{
		{"missing_auth", "", "", origin, false},
		{"wrong_password", "artex-crawl", "incorrect", origin, false},
		{"outside_scope", "artex-crawl", password,
			"https://localhost:1", false},
		{"valid_chain", "artex-crawl", password, origin, true},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			proxyURL, err := url.Parse("http://" + managedAddr)
			if err != nil {
				t.Fatal(err)
			}

			if tc.username != "" {
				proxyURL.User = url.UserPassword(
					tc.username, tc.password,
				)
			}

			transport := &http.Transport{
				Proxy: http.ProxyURL(proxyURL),
				TLSClientConfig: &tls.Config{
					RootCAs: roots,
				},
			}

			defer transport.CloseIdleConnections()

			client := &http.Client{
				Transport: transport,
				Timeout:   15 * time.Second,
			}

			before := hits.Load()

			resp, err := client.Get(
				tc.target + "/api/profile",
			)

			if !tc.allowed {
				if err == nil {
					resp.Body.Close()
					t.Fatal("Unauthorized CONNECT accepted")
				}

				if hits.Load() != before {
					t.Fatal("Rejected request reached target")
				}

				t.Log("PASS: Unauthorized connection rejected")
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

			if resp.StatusCode != http.StatusOK {
				t.Fatalf("status=%d body=%s", resp.StatusCode, body)
			}

			t.Logf("HTTP status: %d", resp.StatusCode)
		})
	}

	if hits.Load() != 1 {
		t.Fatalf("Unexpected target hits: %d", hits.Load())
	}

	if verified.Load() != 1 {
		t.Fatalf("Unexpected verified ownership: %d", verified.Load())
	}

	count := func(q string, args ...any) int {
		t.Helper()
		var n int

		if err := tr.DB().QueryRow(q, args...).Scan(&n); err != nil {
			t.Fatal(err)
		}

		return n
	}

	ownedSQL := `SELECT count(*)
        FROM exchanges
        WHERE crawl_project_id = ?
          AND crawl_task_id = ?
          AND crawl_session_id = ?
          AND crawl_account_tag = ?
          AND crawl_role_tag = ?
          AND crawl_proxy_port = ?
          AND crawl_target_origin = ?`

	owned := 0

	for i := 0; i < 50; i++ {
		owned = count(
			ownedSQL,
			"https_lab",
			"13",
			"session-a",
			"admin01",
			"admin",
			8100,
			origin,
		)

		if owned == 1 {
			break
		}

		time.Sleep(100 * time.Millisecond)
	}

	if owned != 1 {
		t.Fatalf("Expected one owned exchange, got %d", owned)
	}

	totalOwned := count(`SELECT count(*)
        FROM exchanges
        WHERE crawl_session_id IS NOT NULL`)

	if totalOwned != 1 {
		t.Fatalf("Unexpected owned exchanges: %d", totalOwned)
	}

	bodies := count(`SELECT count(*)
        FROM exchanges e
        JOIN exchange_bodies b ON e.id = b.id
        WHERE e.crawl_session_id = ?`,
		"session-a",
	)

	if bodies != 1 {
		t.Fatal("Missing captured exchange body")
	}

	crossSession := count(`SELECT count(*)
        FROM exchanges
        WHERE crawl_task_id = ?
        AND crawl_session_id = ?`,
		"13", "session-b",
	)

	if crossSession != 0 {
		t.Fatal("Cross-session ownership detected")
	}

	t.Logf("PASS: SQLite owned exchanges=%d", owned)
	t.Logf("PASS: SQLite exchange bodies=%d", bodies)
	t.Logf("PASS: Cross-session records=%d", crossSession)
	t.Log("PASS: Full HTTPS traffic recording")

}
