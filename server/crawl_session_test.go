package server

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestCrawlSessionLoader(t *testing.T) {
	dir := t.TempDir()

	if err := os.Chmod(dir, 0700); err != nil {
		t.Fatal(err)
	}

	admin := CrawlSession{
		SessionID:  "session-admin",
		ProjectID:  "PRJ-001",
		AccountTag: "admin01",
		RoleTag:    "admin",
		ProxyPort:  8081,
		ProxyURL:   "http://host.docker.internal:8081",
		TargetURL:  "http://host.docker.internal:5000",
		PID:        1001,
	}

	user := admin
	user.SessionID = "session-user"
	user.AccountTag = "user01"
	user.RoleTag = "user"
	user.ProxyPort = 8082
	user.ProxyURL = "http://host.docker.internal:8082"
	user.PID = 1002

	for _, session := range []CrawlSession{admin, user} {
		data, err := json.Marshal(session)
		if err != nil {
			t.Fatal(err)
		}

		path := filepath.Join(
			dir, session.SessionID+".json",
		)

		if err := os.WriteFile(path, data, 0600); err != nil {
			t.Fatal(err)
		}

		loaded, err := loadCrawlSession(
			dir, session.SessionID,
		)

		if err != nil {
			t.Fatal(err)
		}

		if *loaded != session {
			t.Fatal("session mismatch")
		}
	}

	adminBinding := admin.ToBinding("10")
	userBinding := user.ToBinding("11")

	if err := adminBinding.Validate(); err != nil {
		t.Fatal(err)
	}

	if err := userBinding.Validate(); err != nil {
		t.Fatal(err)
	}

	if adminBinding.ProxyURL == userBinding.ProxyURL {
		t.Fatal("proxy separation failed")
	}

	if adminBinding.SessionID == userBinding.SessionID {
		t.Fatal("session separation failed")
	}

	if _, err := loadCrawlSession(dir, "../admin"); err == nil {
		t.Fatal("unsafe session ID accepted")
	}

	if _, err := loadCrawlSession(dir, "missing"); err == nil {
		t.Fatal("missing session accepted")
	}

	invalid := admin
	invalid.ProxyPort = 8082

	if err := invalid.Validate(); err == nil {
		t.Fatal("proxy mismatch accepted")
	}

	t.Log("PASS: Admin session loaded")
	t.Log("PASS: User session loaded")
	t.Log("PASS: Session-to-binding conversion")
	t.Log("PASS: Independent proxy configuration")
	t.Log("PASS: Unsafe session ID rejected")
	t.Log("PASS: Missing session rejected")
	t.Log("PASS: Proxy mismatch rejected")
}
