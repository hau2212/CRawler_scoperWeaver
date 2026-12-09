package crawlscope

import "testing"

func TestNormalizeOrigin(t *testing.T) {
	tests := []struct {
		input string
		want  string
	}{
		{
			"https://app.example.test/dashboard",
			"https://app.example.test",
		},
		{
			"https://app.example.test:443/login",
			"https://app.example.test",
		},
		{
			"http://app.example.test:80",
			"http://app.example.test",
		},
		{
			"https://app.example.test:8443",
			"https://app.example.test:8443",
		},
		{
			"http://host.docker.internal:5000",
			"http://host.docker.internal:5000",
		},
	}

	for _, tc := range tests {
		got, err := NormalizeOrigin(tc.input)

		if err != nil || got != tc.want {
			t.Errorf(
				"input=%q got=%q want=%q err=%v",
				tc.input, got, tc.want, err,
			)
		}
	}
}

func TestOriginAllowed(t *testing.T) {
	allowed := []string{
		"https://app.example.test",
		"https://api.example.test",
	}

	tests := []struct {
		target string
		want   bool
	}{
		{"https://app.example.test/home", true},
		{"https://api.example.test/items", true},
		{"https://app.example.test:443", true},
		{"http://app.example.test", false},
		{"https://app.example.test:8443", false},
		{"https://other.example.test", false},
		{"https://app.example.test.other.test", false},
		{"https://app.example.test@other.test", false},
		{"ftp://app.example.test", false},
		{"javascript:alert(1)", false},
	}

	for _, tc := range tests {
		if got := OriginAllowed(tc.target, allowed); got != tc.want {
			t.Errorf("target=%q got=%v want=%v",
				tc.target, got, tc.want)
		}
	}
}

func TestProjectIsolation(t *testing.T) {
	projectA := []string{"https://a.example.test"}
	projectB := []string{"https://b.example.test"}

	if !OriginAllowed("https://a.example.test", projectA) {
		t.Fatal("project A rejected its approved origin")
	}

	if OriginAllowed("https://b.example.test", projectA) {
		t.Fatal("cross-project scope violation")
	}

	if OriginAllowed("https://a.example.test", projectB) {
		t.Fatal("cross-project scope violation")
	}
}

func TestEmptyScope(t *testing.T) {
	if OriginAllowed("https://app.example.test", nil) {
		t.Fatal("empty scope must deny access")
	}
}

func TestInvalidScope(t *testing.T) {
	allowed := []string{
		"https://app.example.test",
		"invalid-origin",
	}

	if OriginAllowed("https://app.example.test", allowed) {
		t.Fatal("invalid scope must deny access")
	}
}
