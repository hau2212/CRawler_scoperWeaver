package crawlscope

import "testing"

func TestRequestPolicy(t *testing.T) {

	p := RequestPolicy{
		AllowedOrigins: []string{
			"https://app.example.test",
		},
		AllowedMethods: []string{
			"GET",
			"HEAD",
			"POST",
		},
		AllowedPostPaths: []string{
			"/auth/session",
		},
	}

	tests := []struct {
		name   string
		method string
		target string
		want   bool
	}{
		{
			"approved GET",
			"GET",
			"https://app.example.test/dashboard",
			true,
		},
		{
			"approved HEAD",
			"HEAD",
			"https://app.example.test",
			true,
		},
		{
			"approved POST",
			"POST",
			"https://app.example.test/auth/session",
			true,
		},
		{
			"unapproved POST",
			"POST",
			"https://app.example.test/orders",
			false,
		},
		{
			"delete rejected",
			"DELETE",
			"https://app.example.test/orders",
			false,
		},
		{
			"outside scope",
			"GET",
			"https://outside.example.test",
			false,
		},
		{
			"protocol mismatch",
			"GET",
			"http://app.example.test",
			false,
		},
		{
			"encoded path rejected",
			"POST",
			"https://app.example.test/auth%2fsession",
			false,
		},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {

			got := p.Allows(tc.method, tc.target)

			if got != tc.want {
				t.Errorf(
					"got=%v want=%v",
					got, tc.want,
				)
			}
		})
	}
}

func TestEmptyRequestPolicy(t *testing.T) {

	p := RequestPolicy{}

	if p.Allows(
		"GET",
		"https://app.example.test",
	) {
		t.Fatal("empty policy accepted")
	}
}

func TestRequestPolicyIsolation(t *testing.T) {

	a := RequestPolicy{
		AllowedOrigins: []string{
			"https://a.example.test",
		},
		AllowedMethods: []string{"GET"},
	}

	b := RequestPolicy{
		AllowedOrigins: []string{
			"https://b.example.test",
		},
		AllowedMethods: []string{"GET"},
	}

	if a.Allows("GET", "https://b.example.test") {
		t.Fatal("project A crossed scope")
	}

	if b.Allows("GET", "https://a.example.test") {
		t.Fatal("project B crossed scope")
	}
}
