// Package crawlproof authenticates managed HTTP capture attribution. It does
// not grant task access or authorize network operations.
package crawlproof

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"github.com/Autumn-27/artex/internal/crawlscope"
	"regexp"
	"strconv"
	"strings"
	"sync"
	"time"
)

const Header = "X-Artex-Crawl-Proof"
const Window = 30 * time.Second

// MaxBody bounds a signed request body (uploads included). Keep equal to
// MAX_BODY in crawler-poc/proxy/crawl_attestation.py.
const MaxBody = 16 << 20
const MaxNonces = 65536

var identifier = regexp.MustCompile(`^[A-Za-z0-9_-]{1,128}$`)
var hex32 = regexp.MustCompile(`^[0-9a-f]{32}$`)
var hex64 = regexp.MustCompile(`^[0-9a-f]{64}$`)
var errInvalid = errors.New("invalid crawl proof")

// Request contains the original HTTP request, before any rewrite. URI is the
// exact escaped origin-form path and query. No credentials belong in Proof.
type Request struct {
	Method, Origin, URI string
	Body                []byte
}

func (r Request) valid() bool {
	origin, err := crawlscope.CanonicalOrigin(r.Origin)

	if err != nil || origin != r.Origin {
		return false
	}

	if len(r.URI) == 0 || len(r.URI) > 4096 || !strings.HasPrefix(r.URI, "/") || strings.HasPrefix(r.URI, "//") || strings.Contains(r.URI, "#") || len(r.Body) > MaxBody {
		return false
	}
	for _, c := range r.URI {
		if c < 33 || c > 126 {
			return false
		}
	}
	if r.Method == "CONNECT" {
		return strings.HasPrefix(r.Origin, "https://") &&
			r.URI == "/" && len(r.Body) == 0
	}

	// The proof only attributes a request; whether the method may be sent
	// is decided by the project request policy (lab_full for writes).
	switch r.Method {
	case "GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS":
		return true
	}
	return false
}
func message(session, stamp, nonce string, r Request) []byte {
	sum := sha256.Sum256(r.Body)
	return []byte(strings.Join([]string{"ARTEX-CRAWL-V1", session, stamp, nonce, r.Method, r.Origin, r.URI, hex.EncodeToString(sum[:])}, "\n"))
}

// Verifier is per process. A successful proof is single-use within this
// process; restart-persistent replay protection is not yet implemented.
// The lookup callback must return a protected per-session key, and must
// independently validate the registered session, task and target binding.
type Verifier struct {
	mu   sync.Mutex
	seen map[string]time.Time
}
type Lookup func(session string, request Request) ([]byte, error)

func (v *Verifier) Verify(proof string, r Request, now time.Time, lookup Lookup) (string, error) {
	if len(proof) > 300 || !r.valid() || lookup == nil {
		return "", errInvalid
	}
	p := strings.Split(proof, ".")
	if len(p) != 5 || p[0] != "v1" || !identifier.MatchString(p[1]) || !hex32.MatchString(p[3]) || !hex64.MatchString(p[4]) {
		return "", errInvalid
	}
	n, err := strconv.ParseInt(p[2], 10, 64)
	if err != nil || n <= 0 || strconv.FormatInt(n, 10) != p[2] || n < now.Unix()-int64(Window/time.Second) || n > now.Unix()+int64(Window/time.Second) {
		return "", errInvalid
	}
	key, err := lookup(p[1], r)
	if err != nil || len(key) != 32 {
		return "", errInvalid
	}
	mac := hmac.New(sha256.New, key)
	mac.Write(message(p[1], p[2], p[3], r))
	sig, err := hex.DecodeString(p[4])
	if err != nil || !hmac.Equal(sig, mac.Sum(nil)) {
		return "", errInvalid
	}
	v.mu.Lock()
	defer v.mu.Unlock()
	if v.seen == nil {
		v.seen = make(map[string]time.Time)
	}
	// Entries remain through the entire inclusive timestamp acceptance window.
	for k, expiry := range v.seen {
		if now.After(expiry) {
			delete(v.seen, k)
		}
	}
	k := p[1] + "." + p[3]
	if _, exists := v.seen[k]; exists || len(v.seen) >= MaxNonces {
		return "", errInvalid
	}
	v.seen[k] = time.Unix(n, 0).Add(Window + time.Second)
	return p[1], nil
}
