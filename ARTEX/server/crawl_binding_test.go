package server

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func TestCrawlBindingValidation(t *testing.T) {
	valid := CrawlBinding{
		TaskID:     "10",
		ProjectID:  "PRJ-001",
		SessionID:  "session-admin",
		AccountTag: "admin01",
		RoleTag:    "admin",
		ProxyURL:   "http://host.docker.internal:8081",
		TargetURL:  "http://host.docker.internal:5000",
	}

	if err := valid.Validate(); err != nil {
		t.Fatalf("valid binding rejected: %v", err)
	}

	tests := []struct {
		name string
		edit func(*CrawlBinding)
	}{
		{
			"invalid task",
			func(b *CrawlBinding) {
				b.TaskID = "../10"
			},
		},
		{
			"missing session",
			func(b *CrawlBinding) {
				b.SessionID = ""
			},
		},
		{
			"invalid port",
			func(b *CrawlBinding) {
				b.ProxyURL =
					"http://host.docker.internal:9999"
			},
		},
		{
			"invalid proxy host",
			func(b *CrawlBinding) {
				b.ProxyURL =
					"http://example.com:8081"
			},
		},
		{
			"invalid target",
			func(b *CrawlBinding) {
				b.TargetURL =
					"http://example.com"
			},
		},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			b := valid
			tc.edit(&b)

			if err := b.Validate(); err == nil {
				t.Fatal("invalid binding accepted")
			}
		})
	}

	t.Run("load binding", func(t *testing.T) {
		dir := t.TempDir()

		data, err := json.Marshal(valid)
		if err != nil {
			t.Fatal(err)
		}

		err = os.WriteFile(
			filepath.Join(dir, "10.json"),
			data,
			0600,
		)

		if err != nil {
			t.Fatal(err)
		}

		b, err := loadCrawlBinding(dir, "10")

		if err != nil {
			t.Fatal(err)
		}

		if b.ProxyURL != valid.ProxyURL {
			t.Fatal("proxy mismatch")
		}

		if _, err := loadCrawlBinding(
			dir, "11",
		); err == nil {
			t.Fatal("missing binding accepted")
		}
	})
}

func TestSaveCrawlBinding(t *testing.T) {
	dir := t.TempDir()

	if err := os.Chmod(dir, 0700); err != nil {
		t.Fatal(err)
	}

	b := CrawlBinding{
		TaskID:     "10",
		ProjectID:  "PRJ-001",
		SessionID:  "session-admin",
		AccountTag: "admin01",
		RoleTag:    "admin",
		ProxyURL:   "http://host.docker.internal:8081",
		TargetURL:  "http://host.docker.internal:5000",
	}

	if err := saveCrawlBinding(dir, b); err != nil {
		t.Fatal(err)
	}

	loaded, err := loadCrawlBinding(dir, "10")
	if err != nil {
		t.Fatal(err)
	}

	if *loaded != b {
		t.Fatal("binding mismatch")
	}

	info, err := os.Stat(filepath.Join(dir, "10.json"))
	if err != nil {
		t.Fatal(err)
	}

	if info.Mode().Perm() != 0600 {
		t.Fatal("unsafe file permissions")
	}

	if err := saveCrawlBinding(dir, b); err == nil {
		t.Fatal("duplicate binding accepted")
	}

	invalid := b
	invalid.TaskID = "11"
	invalid.ProxyURL = "http://example.com:8081"

	if err := saveCrawlBinding(dir, invalid); err == nil {
		t.Fatal("invalid binding accepted")
	}

	t.Log("PASS: Binding persistence")
	t.Log("PASS: Binding identity")
	t.Log("PASS: File permissions")
	t.Log("PASS: Duplicate binding rejected")
	t.Log("PASS: Invalid binding rejected")
}
