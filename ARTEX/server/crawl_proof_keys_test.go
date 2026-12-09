package server

import (
	"bytes"
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestCrawlProofKeyLookupV63(t *testing.T) {
	d := t.TempDir()
	for _, name := range []string{"crawl-bindings", "crawl-sessions", "crawl-reservations", "crawl-proof-keys"} {
		if err := os.Mkdir(filepath.Join(d, name), 0700); err != nil {
			t.Fatal(err)
		}
	}
	s := CrawlSession{SessionID: "session-a", ProjectID: "project-a", AccountTag: "alice", RoleTag: "user", ProxyPort: 8081, ProxyURL: "http://host.docker.internal:8081", TargetURL: "http://host.docker.internal:5101", PID: 123}
	write := func(path string, b []byte) {
		t.Helper()
		if err := os.WriteFile(filepath.Join(d, path), b, 0600); err != nil {
			t.Fatal(err)
		}
	}
	b, err := json.Marshal(s)
	if err != nil {
		t.Fatal(err)
	}
	write("crawl-sessions/session-a.json", b)
	write("crawl-reservations/session-a.lock", nil)
	key := bytes.Repeat([]byte{42}, 32)
	write("crawl-proof-keys/session-a.key", key)
	checkDenied := func() {
		t.Helper()
		if _, _, _, err := resolveCrawlProofIdentity(d, s.SessionID, s.TargetURL); err == nil {
			t.Fatal("unexpected identity")
		}
	}
	checkDenied() // no bound task
	if err := saveCrawlBinding(filepath.Join(d, "crawl-bindings"), s.ToBinding("1")); err != nil {
		t.Fatal(err)
	}
	binding, session, got, err := resolveCrawlProofIdentity(d, s.SessionID, s.TargetURL)
	if err != nil || binding.TaskID != "1" || *session != s || !bytes.Equal(got, key) {
		t.Fatal("valid identity rejected", err)
	}
	if _, _, _, err := resolveCrawlProofIdentity(d, s.SessionID, "http://host.docker.internal:5102"); err == nil {
		t.Fatal("wrong origin accepted")
	}
	kp := filepath.Join(d, "crawl-proof-keys/session-a.key")
	if err := os.Chmod(kp, 0644); err != nil {
		t.Fatal(err)
	}
	checkDenied()
	if err := os.Chmod(kp, 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.Remove(kp); err != nil {
		t.Fatal(err)
	}
	checkDenied()
	write("crawl-proof-keys/session-a.key", key)
	if err := saveCrawlBinding(filepath.Join(d, "crawl-bindings"), s.ToBinding("2")); err != nil {
		t.Fatal(err)
	}
	checkDenied()
	t.Log("PASS: bound identity, key permissions, missing key, target mismatch, ambiguous binding")
}
