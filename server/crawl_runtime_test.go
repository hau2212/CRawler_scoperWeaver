package server

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestCrawlRuntimeBinding(t *testing.T) {
	dir := t.TempDir()

	sessionDir := filepath.Join(dir, "crawl-sessions")
	bindingDir := filepath.Join(dir, "crawl-bindings")

	for _, path := range []string{sessionDir, bindingDir} {
		if err := os.Mkdir(path, 0700); err != nil {
			t.Fatal(err)
		}
	}

	session := CrawlSession{
		SessionID:  "session-admin",
		ProjectID:  "PRJ-001",
		AccountTag: "admin01",
		RoleTag:    "admin",
		ProxyPort:  8081,
		ProxyURL:   "http://host.docker.internal:8081",
		TargetURL:  "http://host.docker.internal:5000",
		PID:        1001,
	}

	sessionPath := filepath.Join(
		sessionDir,
		session.SessionID+".json",
	)

	writeSession := func(s CrawlSession) {
		t.Helper()

		data, err := json.Marshal(s)
		if err != nil {
			t.Fatal(err)
		}

		if err := os.WriteFile(
			sessionPath, data, 0600,
		); err != nil {
			t.Fatal(err)
		}
	}

	writeSession(session)

	binding := session.ToBinding("10")

	if err := saveCrawlBinding(
		bindingDir, binding,
	); err != nil {
		t.Fatal(err)
	}

	t.Run("valid_binding", func(t *testing.T) {
		result, err := resolveCrawlBinding(dir, "10")

		if err != nil {
			t.Fatal(err)
		}

		if *result != binding {
			t.Fatal("runtime binding mismatch")
		}
	})

	t.Run("missing_binding", func(t *testing.T) {
		if _, err := resolveCrawlBinding(
			dir, "11",
		); err == nil {
			t.Fatal("missing binding accepted")
		}
	})

	t.Run("account_mismatch", func(t *testing.T) {
		modified := session
		modified.AccountTag = "user01"

		writeSession(modified)

		if _, err := resolveCrawlBinding(
			dir, "10",
		); err == nil {
			t.Fatal("account mismatch accepted")
		}

		writeSession(session)
	})

	t.Run("proxy_mismatch", func(t *testing.T) {
		modified := session
		modified.ProxyPort = 8082
		modified.ProxyURL =
			"http://host.docker.internal:8082"

		writeSession(modified)

		if _, err := resolveCrawlBinding(
			dir, "10",
		); err == nil {
			t.Fatal("proxy mismatch accepted")
		}

		writeSession(session)
	})

	t.Run("expired_registration", func(t *testing.T) {
		if err := os.Remove(sessionPath); err != nil {
			t.Fatal(err)
		}

		if _, err := resolveCrawlBinding(
			dir, "10",
		); err == nil {
			t.Fatal("missing registration accepted")
		}
	})
}
