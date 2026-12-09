package traffic

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"fmt"
	"strings"
	"testing"
	"time"
)

func TestCrawlNativeConnectProofV7(t *testing.T) {

	origin := "https://host.docker.internal:5443"
	key := make([]byte, 32)

	tr := &Traffic{}

	tr.SetCrawlProofResolver(
		func(id, target string) (
			CrawlProofIdentity, []byte, error,
		) {
			if id != "session-a" || target != origin {
				return CrawlProofIdentity{}, nil,
					fmt.Errorf("unknown session or target")
			}

			return CrawlProofIdentity{
				SessionID:    id,
				TargetOrigin: origin,
			}, key, nil
		},
	)

	makeProof := func(method, target string, n int) string {
		stamp := fmt.Sprint(time.Now().Unix())
		nonce := fmt.Sprintf("%032x", n)
		digest := sha256.Sum256(nil)

		message := strings.Join([]string{
			"ARTEX-CRAWL-V1",
			"session-a",
			stamp,
			nonce,
			method,
			target,
			"/",
			hex.EncodeToString(digest[:]),
		}, "\n")

		mac := hmac.New(sha256.New, key)
		mac.Write([]byte(message))

		return strings.Join([]string{
			"v1", "session-a", stamp, nonce,
			hex.EncodeToString(mac.Sum(nil)),
		}, ".")
	}

	valid := makeProof("CONNECT", origin, 1)

	t.Run("valid_connect", func(t *testing.T) {
		id, err := tr.verifyCrawlConnectProof(valid, origin)
		if err != nil || id != "session-a" {
			t.Fatal("valid CONNECT rejected", err)
		}
	})

	t.Run("reject_replay", func(t *testing.T) {
		if _, err := tr.verifyCrawlConnectProof(valid, origin); err == nil {
			t.Fatal("replayed CONNECT accepted")
		}
	})

	t.Run("reject_wrong_origin", func(t *testing.T) {
		p := makeProof("CONNECT", origin, 2)

		if _, err := tr.verifyCrawlConnectProof(
			p, "https://other.example.test",
		); err == nil {
			t.Fatal("wrong origin accepted")
		}
	})

	t.Run("reject_get_proof", func(t *testing.T) {
		p := makeProof("GET", origin, 3)

		if _, err := tr.verifyCrawlConnectProof(p, origin); err == nil {
			t.Fatal("GET proof accepted as CONNECT")
		}
	})

	t.Run("reject_missing_proof", func(t *testing.T) {
		if _, err := tr.verifyCrawlConnectProof("", origin); err == nil {
			t.Fatal("missing proof accepted")
		}
	})
}
