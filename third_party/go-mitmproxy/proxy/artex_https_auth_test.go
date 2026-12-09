package proxy

import (
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestArtexHTTPSAuthenticationGate(t *testing.T) {

	cases := []struct {
		name    string
		allowed bool
		err     error
	}{
		{"reject_request", false, nil},
		{"reject_auth_error", false, errors.New("invalid proof")},
		{"reject_inconsistent_result", true, errors.New("auth error")},
	}

	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {

			p := &Proxy{}
			called := false

			p.SetAuthHTTPSRequest(
				func(w http.ResponseWriter, r *http.Request) (bool, error) {
					called = true

					if r.URL.Scheme != "https" {
						t.Fatal("HTTPS scheme missing")
					}

					if r.URL.Host != "app.example.test" {
						t.Fatal("HTTPS host mismatch")
					}

					return tc.allowed, tc.err
				},
			)

			a := &attacker{proxy: p}

			req := httptest.NewRequest(
				http.MethodGet,
				"/api/products",
				nil,
			)

			req.Host = "app.example.test"

			res := httptest.NewRecorder()

			a.ServeHTTP(res, req)

			if !called {
				t.Fatal("authentication hook not called")
			}

			if res.Code != http.StatusForbidden {
				t.Fatalf("unexpected status: %d", res.Code)
			}
		})
	}
}
