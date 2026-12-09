package server

import "testing"

func TestDynamicTargetV7(t *testing.T) {

	cases := []struct {
		name   string
		flag   string
		target string
		valid  bool
	}{
		{
			"Legacy HTTP",
			"0",
			"http://host.docker.internal:5101",
			true,
		},
		{
			"HTTPS disabled",
			"0",
			"https://host.docker.internal:5443",
			false,
		},
		{
			"HTTPS enabled",
			"1",
			"https://host.docker.internal:5443",
			true,
		},
		{
			"Dynamic domain",
			"1",
			"https://app.example.test",
			true,
		},
		{
			"Dynamic port",
			"1",
			"https://app.example.test:8443",
			true,
		},
		{
			"Reject URL credentials",
			"1",
			"https://user@app.example.test",
			false,
		},
		{
			"Reject target path",
			"1",
			"https://app.example.test/login",
			false,
		},
		{
			"Reject invalid protocol",
			"1",
			"ftp://app.example.test",
			false,
		},
		{
			"Reject invalid port",
			"1",
			"https://app.example.test:99999",
			false,
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			t.Setenv(
				"ARTEX_CRAWL_PROJECT_SCOPE_ENABLED",
				tc.flag,
			)

			if got := validCrawlTarget(tc.target); got != tc.valid {
				t.Fatalf(
					"target=%q got=%v want=%v",
					tc.target, got, tc.valid,
				)
			}
		})
	}
}
