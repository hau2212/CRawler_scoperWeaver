package crawlscope

import (
	"strings"
	"testing"
)

const labConfig = `{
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
    "lab": {
      "enabled": true,
      "target_url": "http://host.docker.internal:5000",
      "allowed_origins": ["http://host.docker.internal:5000"],
      "write_policy": "lab_full"
    },
    "ro": {
      "enabled": true,
      "target_url": "https://a.example.test",
      "allowed_origins": ["https://a.example.test"],
      "allowed_methods": ["GET", "HEAD", "POST"],
      "allowed_post_paths": ["/login"],
      "write_policy": "read_only"
    }
  }
}`

func TestLabFullRequiresEnvironmentOptIn(t *testing.T) {
	t.Setenv(LabWritesEnv, "")

	cfg, err := LoadConfig(writeConfig(t, labConfig))
	if err != nil {
		t.Fatal(err)
	}

	if _, err := cfg.ResolvePolicy("lab"); err == nil ||
		!strings.Contains(err.Error(), LabWritesEnv) {
		t.Fatalf("lab_full resolved without %s=1: %v", LabWritesEnv, err)
	}
}

func TestLabFullPolicy(t *testing.T) {
	t.Setenv(LabWritesEnv, "1")

	cfg, err := LoadConfig(writeConfig(t, labConfig))
	if err != nil {
		t.Fatal(err)
	}

	p, err := cfg.ResolvePolicy("lab")
	if err != nil {
		t.Fatal(err)
	}

	if p.WritePolicy != WritePolicyLabFull {
		t.Fatalf("write policy = %q", p.WritePolicy)
	}

	base := "http://host.docker.internal:5000"
	tests := []struct {
		method, target string
		want           bool
	}{
		{"GET", base + "/api/Products", true},
		{"POST", base + "/api/Products", true},
		{"PUT", base + "/api/Products/1", true},
		{"PATCH", base + "/api/Products/1", true},
		{"DELETE", base + "/api/Products/1", true},
		{"OPTIONS", base + "/api/Products", true},
		{"TRACE", base + "/", false},
		{"CONNECT", base + "/", false},
		{"DELETE", "http://host.docker.internal:5001/api/Products/1", false},
		{"DELETE", "https://host.docker.internal:5000/api/Products/1", false},
		{"PUT", base + "/a/../admin", false},
		{"DELETE", base + "/a%2fb", false},
		{"POST", base + "//x", false},
	}

	for _, tc := range tests {
		if got := p.Allows(tc.method, tc.target); got != tc.want {
			t.Errorf("%s %s = %v, want %v", tc.method, tc.target, got, tc.want)
		}
	}
}

func TestReadOnlyPolicyUnchanged(t *testing.T) {
	t.Setenv(LabWritesEnv, "1")

	cfg, err := LoadConfig(writeConfig(t, labConfig))
	if err != nil {
		t.Fatal(err)
	}

	p, err := cfg.ResolvePolicy("ro")
	if err != nil {
		t.Fatal(err)
	}

	if p.WritePolicy != WritePolicyReadOnly {
		t.Fatalf("write policy = %q", p.WritePolicy)
	}

	base := "https://a.example.test"
	for _, tc := range []struct {
		method, target string
		want           bool
	}{
		{"GET", base + "/x", true},
		{"POST", base + "/login", true},
		{"POST", base + "/orders", false},
		{"PUT", base + "/orders/1", false},
		{"DELETE", base + "/orders/1", false},
		{"OPTIONS", base + "/orders", false},
	} {
		if got := p.Allows(tc.method, tc.target); got != tc.want {
			t.Errorf("%s %s = %v, want %v", tc.method, tc.target, got, tc.want)
		}
	}
}

func TestReadOnlyRejectsWriteMethodsInConfig(t *testing.T) {
	cfg, err := LoadConfig(writeConfig(t, strings.Replace(
		labConfig, `"allowed_methods": ["GET", "HEAD", "POST"]`,
		`"allowed_methods": ["GET", "DELETE"]`, 1)))
	if err != nil {
		t.Fatal(err)
	}

	if _, err := cfg.ResolvePolicy("ro"); err == nil {
		t.Fatal("read_only project accepted DELETE in allowed_methods")
	}
}

func TestInvalidWritePolicyRejected(t *testing.T) {
	_, err := LoadConfig(writeConfig(t, strings.Replace(
		labConfig, `"write_policy": "lab_full"`,
		`"write_policy": "anything"`, 1)))
	if err == nil {
		t.Fatal("unknown write policy accepted")
	}
}
