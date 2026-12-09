package server

import "testing"

func TestDynamicRuntimeGuardV7(t *testing.T) {

	t.Setenv(
		"ARTEX_CRAWL_PROJECT_SCOPE_ENABLED",
		"0",
	)

	dataDir := t.TempDir()

	cases := []struct {
		name   string
		target string
		valid  bool
	}{
		{
			"Allow legacy HTTP",
			"http://host.docker.internal:5101",
			true,
		},
		{
			"Reject HTTPS without scope",
			"https://host.docker.internal:5443",
			false,
		},
		{
			"Reject external HTTP without scope",
			"http://app.example.test",
			false,
		},
		{
			"Reject external HTTPS without scope",
			"https://app.example.test",
			false,
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {

			binding := CrawlBinding{
				TargetURL: tc.target,
			}

			err := enforceRuntimeProjectPolicy(
				dataDir,
				binding,
			)

			if tc.valid && err != nil {
				t.Fatal(err)
			}

			if !tc.valid && err == nil {
				t.Fatal("unapproved target accepted")
			}
		})
	}
}

func TestDynamicRuntimeMissingPolicyV7(t *testing.T) {

	t.Setenv(
		"ARTEX_CRAWL_PROJECT_SCOPE_ENABLED",
		"1",
	)

	binding := CrawlBinding{
		ProjectID: "https_lab",
		TargetURL: "https://host.docker.internal:5443",
	}

	err := enforceRuntimeProjectPolicy(
		t.TempDir(),
		binding,
	)

	if err == nil {
		t.Fatal("missing project policy accepted")
	}
}
