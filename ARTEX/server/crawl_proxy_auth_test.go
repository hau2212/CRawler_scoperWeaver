package server

import (
	"os"
	"path/filepath"
	"testing"
)

func TestCrawlProxyCredentialV63(t *testing.T) {
	key := make([]byte, 32)
	for i := range key {
		key[i] = byte(i)
	}
	a, err := crawlProxyPassword(key, "session-a")
	if err != nil || a != "20d4d4ecf8f767ebe581746d6812e07129717ef10fee5daae78caf547c4871c5" {
		t.Fatal("Python/Go credential vector mismatch")
	}
	b, err := crawlProxyPassword(key, "session-b")
	if err != nil || a == b {
		t.Fatal("session credential not separated")
	}
	if _, err := crawlProxyPassword(key[:31], "session-a"); err == nil {
		t.Fatal("short key accepted")
	}
	if _, err := crawlProxyPassword(key, "../bad"); err == nil {
		t.Fatal("invalid session accepted")
	}
	d := t.TempDir()
	dir := filepath.Join(d, "crawl-proof-keys")
	if err := os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}
	binding := &CrawlBinding{SessionID: "session-a"}
	if _, err := loadCrawlProxyPassword(d, binding); err == nil {
		t.Fatal("missing key accepted")
	}
	path := filepath.Join(dir, "session-a.key")
	if err := os.WriteFile(path, key, 0600); err != nil {
		t.Fatal(err)
	}
	if got, err := loadCrawlProxyPassword(d, binding); err != nil || got != a {
		t.Fatal("valid credential rejected")
	}
	if err := os.Chmod(path, 0644); err != nil {
		t.Fatal(err)
	}
	if _, err := loadCrawlProxyPassword(d, binding); err == nil {
		t.Fatal("unsafe key accepted")
	}
	t.Log("PASS: derived session credential, Python/Go vector and private key checks")
}
