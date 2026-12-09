package crawlscope

import "testing"

func TestCanonicalOrigin(t *testing.T) {
	tests := []struct {
		input string
		want  string
		valid bool
	}{
		{"https://app.example.test",
			"https://app.example.test", true},

		{"https://app.example.test:443",
			"https://app.example.test", true},

		{"https://api.example.test:8443",
			"https://api.example.test:8443", true},

		{"http://app.example.test:8080",
			"http://app.example.test:8080", true},

		{"http://host.docker.internal:5000",
			"http://host.docker.internal:5000", true},

		{"https://app.example.test/login", "", false},
		{"https://app.example.test?x=1", "", false},
		{"https://app.example.test#section", "", false},
		{"https://user@app.example.test", "", false},
		{"ftp://app.example.test", "", false},
		{"https://app.example.test:99999", "", false},
		{"", "", false},
	}

	for _, tc := range tests {
		t.Run(tc.input, func(t *testing.T) {
			got, err := CanonicalOrigin(tc.input)

			if tc.valid {
				if err != nil || got != tc.want {
					t.Fatalf(
						"got=%q want=%q err=%v",
						got, tc.want, err,
					)
				}
			} else if err == nil {
				t.Fatal("invalid origin accepted")
			}
		})
	}
}
