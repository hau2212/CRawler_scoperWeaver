package traffic

import (
	"bytes"
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/Autumn-27/artex/internal/crawlproof"
)

func TestCrawlNativeHTTPSProofGateV7(t *testing.T) {
	tr := &Traffic{}
	key := bytes.Repeat([]byte{42}, 32)
	origin := "https://host.docker.internal:5443"
	tr.SetCrawlProofResolver(func(id, o string) (CrawlProofIdentity, []byte, error) {
		if id != "session-a" || o != origin {
			return CrawlProofIdentity{}, nil, fmt.Errorf("unknown")
		}
		return CrawlProofIdentity{ProjectID: "p1", TaskID: "13", SessionID: id, AccountTag: "alice", RoleTag: "user", ProxyPort: 8093, TargetOrigin: o}, key, nil
	})
	makeRequest := func(n int) *http.Request {
		req := httptest.NewRequest("POST", origin+"/login?x=%2F", strings.NewReader("a=1"))
		stamp := fmt.Sprint(time.Now().Unix())
		nonce := fmt.Sprintf("%032x", n)
		digest := sha256.Sum256([]byte("a=1"))
		message := strings.Join([]string{"ARTEX-CRAWL-V1", "session-a", stamp, nonce, "POST", origin, "/login?x=%2F", hex.EncodeToString(digest[:])}, "\n")
		mac := hmac.New(sha256.New, key)
		mac.Write([]byte(message))
		req.Header.Set(crawlproof.Header, strings.Join([]string{"v1", "session-a", stamp, nonce, hex.EncodeToString(mac.Sum(nil))}, "."))
		req.Header.Set("X-Account-Tag", "fake")
		return req
	}
	r := makeRequest(1)
	proof := r.Header.Get(crawlproof.Header)
	ok, err := tr.authenticateCrawlHTTPSRequest(nil, r)
	if !ok || err != nil || authenticatedCrawlOwner(r) == nil || authenticatedCrawlOwner(r).TaskID != "13" || r.Header.Get(crawlproof.Header) != "" || r.Header.Get("X-Account-Tag") != "alice" {
		t.Fatal("valid request not attributed", err)
	}
	b := make([]byte, 3)
	if _, err := r.Body.Read(b); err != nil || string(b) != "a=1" {
		t.Fatal("body not restored", err)
	}
	deny := func(req *http.Request) {
		t.Helper()
		ok, err := tr.authenticateCrawlHTTPSRequest(nil, req)
		if ok || err == nil || req.Header.Get(crawlproof.Header) != "" || authenticatedCrawlOwner(req) != nil {
			t.Fatal("invalid request accepted or leaked proof")
		}
	}
	replay := makeRequest(1)
	replay.Header.Set(crawlproof.Header, proof)
	deny(replay)
	dup := makeRequest(2)
	dup.Header["x-artex-crawl-proof"] = []string{"extra"}
	deny(dup)
	large := makeRequest(3)
	large.ContentLength = crawlproof.MaxBody + 1
	deny(large)
	wrong := makeRequest(4)
	wrong.URL.Host = "host.docker.internal:5102"
	wrong.Host = wrong.URL.Host
	deny(wrong)
	chunked := makeRequest(5)
	chunked.TransferEncoding = []string{"chunked"}
	deny(chunked)
	upgrade := makeRequest(6)
	upgrade.Header.Set("Upgrade", "websocket")
	deny(upgrade)
	legacy := httptest.NewRequest("GET", origin+"/profile", nil)
	legacy.Header.Set("X-Account-Tag", "alice")
	if ok, err := tr.authenticateCrawlHTTPSRequest(nil, legacy); !ok || err != nil || authenticatedCrawlOwner(legacy) != nil {
		t.Fatal("legacy ownership regression")
	}
	tr.SetCrawlProofResolver(nil)
	deny(makeRequest(7))
}
