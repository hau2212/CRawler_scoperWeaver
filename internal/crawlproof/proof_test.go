package crawlproof

import (
	"errors"
	"sync"
	"sync/atomic"
	"testing"
	"time"
)

const fixture = "v1.session-a.1800000000.0123456789abcdef0123456789abcdef.8248b130bc71b0de6afe2b7b54b34dff4482ba850f17d9d5eca64fa314bf25c2"

func testLookup(session string, r Request) ([]byte, error) {
	if session != "session-a" {
		return nil, errors.New("not registered")
	}
	k := make([]byte, 32)
	for i := range k {
		k[i] = byte(i)
	}
	return k, nil
}
func TestCrawlProofV63(t *testing.T) {
	now := time.Unix(1800000000, 0)
	r := Request{"POST", "http://host.docker.internal:5101", "/login?x=%2F", []byte("a=1")}
	v := new(Verifier)
	if id, e := v.Verify(fixture, r, now, testLookup); e != nil || id != "session-a" {
		t.Fatal("Python fixture rejected", e)
	}
	if _, e := v.Verify(fixture, r, now, testLookup); e == nil {
		t.Fatal("replay accepted")
	}
	for _, tc := range []struct {
		name, proof string
		r           Request
		now         time.Time
	}{
		{"body", fixture, Request{r.Method, r.Origin, r.URI, []byte("a=2")}, now},
		{"method", fixture, Request{"GET", r.Origin, r.URI, r.Body}, now},
		{"origin", fixture, Request{r.Method, "http://host.docker.internal:5102", r.URI, r.Body}, now},
		{"query", fixture, Request{r.Method, r.Origin, "/login?x=%2f", r.Body}, now},
		{"session", "v1.session-b" + fixture[len("v1.session-a"):], r, now},
		{"expired", fixture, r, now.Add(31 * time.Second)},
		{"future", fixture, r, now.Add(-31 * time.Second)},
		{"malformed", fixture + "x", r, now},
		{"forbidden", fixture, Request{"POST", r.Origin, "/profile/update", r.Body}, now},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if _, e := new(Verifier).Verify(tc.proof, tc.r, tc.now, testLookup); e == nil {
				t.Fatal("invalid proof accepted")
			}
		})
	}
	wrong := func(string, Request) ([]byte, error) { return make([]byte, 32), nil }
	if _, e := new(Verifier).Verify(fixture, r, now, wrong); e == nil {
		t.Fatal("wrong key accepted")
	}
	var wg sync.WaitGroup
	var accepted atomic.Int32
	v = new(Verifier)
	for i := 0; i < 32; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			if _, e := v.Verify(fixture, r, now, testLookup); e == nil {
				accepted.Add(1)
			}
		}()
	}
	wg.Wait()
	if accepted.Load() != 1 {
		t.Fatal("concurrent replay accepted", accepted.Load())
	}
	t.Log("PASS: Python/Go compatibility, request binding, expiry, wrong key and concurrent replay rejection")
}
