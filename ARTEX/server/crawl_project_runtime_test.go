package server

import (
	"os"
	"path/filepath"
	"testing"
)

func TestCrawlProjectRuntimeConfig(t *testing.T) {

	dataDir := t.TempDir()
	dir := filepath.Join(dataDir, "crawl-projects")
	path := filepath.Join(dir, "projects.json")

	if err := os.Mkdir(dir, 0700); err != nil {
		t.Fatal(err)
	}

	raw := `{
	  "schema_version": "7.0",
	  "defaults": {
	    "supported_protocols": ["http", "https"],
	    "allowed_methods": ["GET", "HEAD"],
	    "verify_upstream_tls": true,
	    "enforce_scope": true,
	    "proxy_authentication": true,
	    "crawl_proof": true,
	    "allow_out_of_scope_redirect": false,
	    "allow_destructive_actions": false
	  },
	  "projects": {
	    "test_a": {
	      "enabled": true,
	      "target_url": "https://a.example.test",
	      "allowed_origins": ["https://a.example.test"]
	    },
	    "test_b": {
	      "enabled": true,
	      "target_url": "https://b.example.test",
	      "allowed_origins": ["https://b.example.test"]
	    }
	  }
	}`

	if err := os.WriteFile(
		path, []byte(raw), 0600,
	); err != nil {
		t.Fatal(err)
	}

	t.Run("approved project", func(t *testing.T) {

		b := CrawlBinding{
			ProjectID: "test_a",
			TargetURL: "https://a.example.test",
		}

		if err := validateRuntimeProjectPolicy(
			dataDir, b,
		); err != nil {
			t.Fatal(err)
		}
	})

	t.Run("cross project rejected", func(t *testing.T) {

		b := CrawlBinding{
			ProjectID: "test_a",
			TargetURL: "https://b.example.test",
		}

		if err := validateRuntimeProjectPolicy(
			dataDir, b,
		); err == nil {
			t.Fatal("cross-project target accepted")
		}
	})

	t.Run("unknown project rejected", func(t *testing.T) {

		b := CrawlBinding{
			ProjectID: "unknown",
			TargetURL: "https://a.example.test",
		}

		if err := validateRuntimeProjectPolicy(
			dataDir, b,
		); err == nil {
			t.Fatal("unknown project accepted")
		}
	})

	t.Run("unsafe file rejected", func(t *testing.T) {

		if err := os.Chmod(path, 0666); err != nil {
			t.Fatal(err)
		}

		defer os.Chmod(path, 0600)

		if _, err := loadCrawlProjectConfig(
			dataDir,
		); err == nil {
			t.Fatal("unsafe configuration accepted")
		}
	})

	t.Run("missing configuration rejected", func(t *testing.T) {

		if _, err := loadCrawlProjectConfig(
			t.TempDir(),
		); err == nil {
			t.Fatal("missing configuration accepted")
		}
	})
}

func TestCrawlProjectPolicyFeatureFlag(t *testing.T) {

	binding := CrawlBinding{
		ProjectID: "unknown",
		TargetURL: "https://unknown.example.test",
	}

	dir := t.TempDir()

	t.Setenv("ARTEX_CRAWL_PROJECT_SCOPE_ENABLED", "0")

	if err := enforceRuntimeProjectPolicy(
		dir, binding,
	); err == nil {
		t.Fatal("dynamic target accepted with scope disabled")
	}

	t.Setenv("ARTEX_CRAWL_PROJECT_SCOPE_ENABLED", "1")

	if err := enforceRuntimeProjectPolicy(
		dir, binding,
	); err == nil {
		t.Fatal("enabled policy accepted missing config")
	}
}
