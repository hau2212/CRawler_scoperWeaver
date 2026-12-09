package server

import (
	"testing"

	"github.com/Autumn-27/artex/internal/crawlscope"
)

func TestCrawlDynamicRequestPolicyV7(t *testing.T) {

	origin := "https://app.example.test"

	policy := crawlscope.RequestPolicy{
		AllowedOrigins:   []string{origin},
		AllowedMethods:   []string{"GET", "HEAD", "POST"},
		AllowedPostPaths: []string{"/api/auth/signin"},
	}

	cases := []struct {
		method  string
		uri     string
		allowed bool
	}{
		{"GET", "/api/profile", true},
		{"HEAD", "/api/profile", true},
		{"POST", "/api/auth/signin", true},
		{"POST", "/login", false},
		{"POST", "/logout", false},
		{"DELETE", "/api/users", false},
		{"PUT", "/api/users", false},
		{"POST", "/api/auth/signin?lang=en", true},
		{"POST", "/api/auth/../auth/signin", false},
		{"POST", "/api/auth/%73ignin", false},
	}

	for _, tc := range cases {
		t.Run(tc.method+"_"+tc.uri, func(t *testing.T) {

			err := validateCrawlRequestPolicy(
				policy,
				origin,
				tc.method,
				tc.uri,
			)

			if (err == nil) != tc.allowed {
				t.Fatalf(
					"expected allowed=%v, got error=%v",
					tc.allowed,
					err,
				)
			}
		})
	}

	if validateCrawlRequestPolicy(
		policy,
		"https://other.example.test",
		"GET",
		"/api/profile",
	) == nil {
		t.Fatal("cross-project origin accepted")
	}

	t.Log("PASS: Dynamic native request policy")
}
