package server

import "testing"

func TestDynamicCrawlSessionV7(t *testing.T) {
	cases := []struct {
		name   string
		flag   string
		target string
		valid  bool
	}{
		{"legacy_http", "0", "http://host.docker.internal:5101", true},
		{"legacy_https_rejected", "0", "https://host.docker.internal:5443", false},
		{"https_lab", "1", "https://host.docker.internal:5443", true},
		{"https_domain", "1", "https://app.example.test", true},
		{"https_custom_port", "1", "https://app.example.test:8443", true},
		{"http_domain", "1", "http://app.example.test", true},
		{"reject_credentials", "1", "https://user@app.example.test", false},
		{"reject_path", "1", "https://app.example.test/login", false},
		{"reject_protocol", "1", "ftp://app.example.test", false},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Setenv("ARTEX_CRAWL_PROJECT_SCOPE_ENABLED", tc.flag)

			s := CrawlSession{
				ProjectID:  "test-project",
				SessionID:  "session-a",
				AccountTag: "admin01",
				RoleTag:    "admin",
				ProxyPort:  8100,
				ProxyURL:   "http://host.docker.internal:8100",
				TargetURL:  tc.target,
				PID:        1234,
			}

			err := s.Validate()

			if (err == nil) != tc.valid {
				t.Fatalf(
					"target=%q expected=%v err=%v",
					tc.target, tc.valid, err,
				)
			}
		})
	}
}
