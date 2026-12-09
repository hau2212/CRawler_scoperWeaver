package crawlproof

import (
	"encoding/json"
	"os"
	"testing"
	"time"
)

func TestPythonGoCompatibilityV7(t *testing.T) {

	raw, err := os.ReadFile("testdata/python_v7.json")
	if err != nil {
		t.Fatal(err)
	}

	var cases []struct {
		Name   string
		Method string
		Origin string
		URI    string
		Body   string
		Proof  string
	}

	if err := json.Unmarshal(raw, &cases); err != nil {
		t.Fatal(err)
	}

	if len(cases) != 4 {
		t.Fatal("unexpected fixture count")
	}

	now := time.Unix(1800000000, 0)

	for _, tc := range cases {
		t.Run(tc.Name, func(t *testing.T) {

			r := Request{
				Method: tc.Method,
				Origin: tc.Origin,
				URI:    tc.URI,
				Body:   []byte(tc.Body),
			}

			v := new(Verifier)

			id, err := v.Verify(
				tc.Proof, r, now, testLookup,
			)

			if err != nil || id != "session-a" {
				t.Fatalf(
					"Python proof rejected: %v",
					err,
				)
			}

			if _, err := v.Verify(
				tc.Proof, r, now, testLookup,
			); err == nil {
				t.Fatal("replay accepted")
			}

			changed := r
			changed.Body = []byte("modified-body")

			if _, err := new(Verifier).Verify(
				tc.Proof, changed, now, testLookup,
			); err == nil {
				t.Fatal("modified body accepted")
			}

			changed = r
			changed.Origin = "https://other.example.test"

			if _, err := new(Verifier).Verify(
				tc.Proof, changed, now, testLookup,
			); err == nil {
				t.Fatal("modified origin accepted")
			}

			t.Log("PASS: Signature, replay and integrity")
		})
	}
}
