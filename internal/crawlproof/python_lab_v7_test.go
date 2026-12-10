package crawlproof

import (
	"encoding/json"
	"os"
	"testing"
	"time"
)

// Python signs lab_full write methods (crawl_attestation.PROOF_METHODS) and the
// native verifier accepts them; whether they may be sent is policy, not proof.
func TestPythonGoLabMethodsV7(t *testing.T) {
	raw, err := os.ReadFile("testdata/python_v7_lab.json")
	if err != nil {
		t.Fatal(err)
	}

	var cases []struct {
		Name, Method, Origin, URI, Body, Proof string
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
			r := Request{Method: tc.Method, Origin: tc.Origin, URI: tc.URI, Body: []byte(tc.Body)}
			if id, err := new(Verifier).Verify(tc.Proof, r, now, testLookup); err != nil || id != "session-a" {
				t.Fatalf("Python lab proof rejected: %v", err)
			}
			changed := r
			changed.Method = "GET"
			if _, err := new(Verifier).Verify(tc.Proof, changed, now, testLookup); err == nil {
				t.Fatal("method change accepted")
			}
		})
	}
}

func TestUnsupportedMethodsStillRejected(t *testing.T) {
	for _, m := range []string{"TRACE", "CONNECT", "PROPFIND", "get"} {
		r := Request{Method: m, Origin: "http://host.docker.internal:5000", URI: "/x"}
		if r.valid() {
			t.Fatalf("%s accepted", m)
		}
	}
}

func TestBodyLimit(t *testing.T) {
	r := Request{Method: "POST", Origin: "http://host.docker.internal:5000", URI: "/upload",
		Body: make([]byte, MaxBody)}
	if !r.valid() {
		t.Fatal("body at MaxBody rejected")
	}
	r.Body = make([]byte, MaxBody+1)
	if r.valid() {
		t.Fatal("body above MaxBody accepted")
	}
}
