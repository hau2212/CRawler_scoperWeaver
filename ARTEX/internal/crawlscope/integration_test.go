package crawlscope

import "testing"

func TestResolveProjectPolicy(t *testing.T) {

	cfg, err := LoadConfig(
		writeConfig(t, testConfig),
	)

	if err != nil {
		t.Fatal(err)
	}

	policy, err := cfg.ResolvePolicy("project_a")

	if err != nil {
		t.Fatal(err)
	}

	if !policy.Allows(
		"GET",
		"https://a.example.test/dashboard",
	) {
		t.Fatal("approved request rejected")
	}

	if policy.Allows(
		"GET",
		"https://b.example.test/dashboard",
	) {
		t.Fatal("cross-project request accepted")
	}

	if policy.Allows(
		"POST",
		"https://a.example.test/login",
	) {
		t.Fatal("unapproved POST accepted")
	}
}

func TestUnknownProjectPolicyRejected(t *testing.T) {

	cfg, err := LoadConfig(
		writeConfig(t, testConfig),
	)

	if err != nil {
		t.Fatal(err)
	}

	if _, err := cfg.ResolvePolicy(
		"unknown",
	); err == nil {
		t.Fatal("unknown project accepted")
	}
}

func TestDisabledProjectPolicyRejected(t *testing.T) {

	cfg, err := LoadConfig(
		writeConfig(t, testConfig),
	)

	if err != nil {
		t.Fatal(err)
	}

	if _, err := cfg.ResolvePolicy(
		"project_disabled",
	); err == nil {
		t.Fatal("disabled project accepted")
	}
}

func TestPolicyCopyIsolation(t *testing.T) {

	cfg, err := LoadConfig(
		writeConfig(t, testConfig),
	)

	if err != nil {
		t.Fatal(err)
	}

	policy, err := cfg.ResolvePolicy("project_a")

	if err != nil {
		t.Fatal(err)
	}

	policy.AllowedOrigins[0] =
		"https://outside.example.test"

	fresh, err := cfg.ResolvePolicy("project_a")

	if err != nil {
		t.Fatal(err)
	}

	if fresh.AllowedOrigins[0] !=
		"https://a.example.test" {
		t.Fatal("project policy was mutated")
	}
}
