package crawlproof

import (
	"encoding/json"
	"os"
	"testing"
	"time"
)

func TestPythonGoConnectProofV7(t *testing.T) {
	raw, err := os.ReadFile("testdata/connect_v7.json")
	if err != nil {
		t.Fatal(err)
	}

	var fixtures []struct {
		Origin string `json:"origin"`
		Proof  string `json:"proof"`
	}

	if err := json.Unmarshal(raw, &fixtures); err != nil {
		t.Fatal(err)
	}

	if len(fixtures) != 3 {
		t.Fatal("expected three fixtures")
	}

	key := make([]byte, 32)
	for i := range key {
		key[i] = byte(i)
	}

	for _, f := range fixtures {
		t.Run(f.Origin, func(t *testing.T) {
			var verifier Verifier

			lookup := func(
				id string, r Request,
			) ([]byte, error) {
				return key, nil
			}

			req := Request{
				Method: "CONNECT",
				Origin: f.Origin,
				URI:    "/",
			}

			now := time.Unix(1800000000, 0)

			id, err := verifier.Verify(
				f.Proof, req, now, lookup,
			)

			if err != nil || id != "session-a" {
				t.Fatal("Python CONNECT proof rejected", err)
			}

			if _, err := verifier.Verify(
				f.Proof, req, now, lookup,
			); err == nil {
				t.Fatal("replay accepted")
			}

			var other Verifier
			req.Origin = "https://other.example.test"

			if _, err := other.Verify(
				f.Proof, req, now, lookup,
			); err == nil {
				t.Fatal("wrong origin accepted")
			}
		})
	}
}
