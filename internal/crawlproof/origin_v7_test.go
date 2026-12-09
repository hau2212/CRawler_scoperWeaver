package crawlproof

import "testing"

func TestDynamicProofOriginV7(t *testing.T) {

	cases := []struct {
		origin string
		valid  bool
	}{
		{"http://host.docker.internal:5101", true},
		{"https://host.docker.internal:5443", true},
		{"https://app.example.test", true},
		{"https://api.example.test:8443", true},

		{"https://app.example.test:443", false},
		{"https://app.example.test/login", false},
		{"https://app.example.test?x=1", false},
		{"https://user@app.example.test", false},
		{"https://app.example.test#x", false},
		{"ftp://app.example.test", false},
		{"https://app.example.test:99999", false},
		{"", false},
	}

	for _, tc := range cases {
		t.Run(tc.origin, func(t *testing.T) {

			r := Request{
				Method: "GET",
				Origin: tc.origin,
				URI:    "/api/products",
			}

			if r.valid() != tc.valid {
				t.Fatalf(
					"origin=%q expected=%v",
					tc.origin, tc.valid,
				)
			}
		})
	}
}
