package crawlscope

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func writeConfig(t *testing.T, content string) string {
	t.Helper()

	path := filepath.Join(t.TempDir(), "config.json")

	if err := os.WriteFile(
		path, []byte(content), 0600,
	); err != nil {
		t.Fatal(err)
	}

	return path
}

const testConfig = `{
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
    "project_a": {
      "enabled": true,
      "target_url": "https://a.example.test",
      "allowed_origins": ["https://a.example.test"]
    },
    "project_b": {
      "enabled": true,
      "target_url": "https://b.example.test",
      "allowed_origins": ["https://b.example.test"]
    },
    "project_disabled": {
      "enabled": false,
      "target_url": "https://c.example.test",
      "allowed_origins": ["https://c.example.test"]
    }
  }
}`

func TestLoadConfig(t *testing.T) {
	cfg, err := LoadConfig(writeConfig(t, testConfig))

	if err != nil {
		t.Fatal(err)
	}

	if len(cfg.Projects) != 3 {
		t.Fatal("unexpected project count")
	}
}

func TestResolveProject(t *testing.T) {
	cfg, err := LoadConfig(writeConfig(t, testConfig))
	if err != nil {
		t.Fatal(err)
	}

	p, err := cfg.ResolveProject("project_a")

	if err != nil {
		t.Fatal(err)
	}

	if p.TargetURL != "https://a.example.test" {
		t.Fatal("incorrect project target")
	}
}

func TestUnknownProjectRejected(t *testing.T) {
	cfg, err := LoadConfig(writeConfig(t, testConfig))
	if err != nil {
		t.Fatal(err)
	}

	if _, err := cfg.ResolveProject("unknown"); err == nil {
		t.Fatal("unknown project accepted")
	}
}

func TestDisabledProjectRejected(t *testing.T) {
	cfg, err := LoadConfig(writeConfig(t, testConfig))
	if err != nil {
		t.Fatal(err)
	}

	if _, err := cfg.ResolveProject(
		"project_disabled",
	); err == nil {
		t.Fatal("disabled project accepted")
	}
}

func TestUnsafeConfigRejected(t *testing.T) {
	raw := strings.Replace(
		testConfig,
		`"enforce_scope": true`,
		`"enforce_scope": false`,
		1,
	)

	if _, err := LoadConfig(
		writeConfig(t, raw),
	); err == nil {
		t.Fatal("unsafe configuration accepted")
	}
}

func TestInvalidProjectScopeRejected(t *testing.T) {
	raw := strings.Replace(
		testConfig,
		`"target_url": "https://a.example.test"`,
		`"target_url": "https://outside.example.test"`,
		1,
	)

	if _, err := LoadConfig(
		writeConfig(t, raw),
	); err == nil {
		t.Fatal("invalid project scope accepted")
	}
}
