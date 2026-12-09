package traffic

import (
	"net/url"
	"testing"
)

func TestDynamicCrawlOwnershipV7(t *testing.T) {

	cases := []struct {
		name   string
		origin string
		target string
		valid  bool
	}{
		{
			"HTTPS Lab",
			"https://host.docker.internal:5443",
			"https://host.docker.internal:5443/api/products",
			true,
		},
		{
			"HTTPS Domain",
			"https://app.example.test",
			"https://app.example.test/api/users",
			true,
		},
		{
			"HTTPS Custom Port",
			"https://app.example.test:8443",
			"https://app.example.test:8443/api/users",
			true,
		},
		{
			"HTTP Regression",
			"http://host.docker.internal:5000",
			"http://host.docker.internal:5000/api/products",
			true,
		},
		{
			"Reject Wrong Host",
			"https://app.example.test",
			"https://other.example.test/api/users",
			false,
		},
		{
			"Reject Wrong Port",
			"https://app.example.test:8443",
			"https://app.example.test:9443/api/users",
			false,
		},
		{
			"Reject Protocol Downgrade",
			"https://app.example.test",
			"http://app.example.test/api/users",
			false,
		},
		{
			"Reject URL Credentials",
			"https://app.example.test",
			"https://user@app.example.test/api/users",
			false,
		},
		{
			"Reject Invalid Registered Origin",
			"https://app.example.test/login",
			"https://app.example.test/api/users",
			false,
		},
		{
			"Canonical Default Port",
			"https://app.example.test",
			"https://app.example.test:443/api/users",
			true,
		},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {

			owner := crawlOwnership{
				ProjectID:    "project_v7",
				TaskID:       "1",
				SessionID:    "session_v7",
				AccountTag:   "admin01",
				RoleTag:      "admin",
				ProxyPort:    8081,
				TargetOrigin: tc.origin,
			}

			u, err := url.Parse(tc.target)
			if err != nil {
				t.Fatal(err)
			}

			err = owner.validate(u)

			if tc.valid && err != nil {
				t.Fatal(err)
			}

			if !tc.valid && err == nil {
				t.Fatal("invalid ownership accepted")
			}
		})
	}
}
