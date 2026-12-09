package main

import (
	"crypto/tls"
	"crypto/x509"
	"fmt"
	"io"
	"net/http"
	"os"
	"time"
)

func main() {

	if len(os.Args) != 3 {
		fmt.Fprintln(os.Stderr,
			"Usage: crawl-tls-test <ca-bundle> <target-url>")
		os.Exit(1)
	}

	pem, err := os.ReadFile(os.Args[1])
	if err != nil {
		panic(err)
	}

	roots, err := x509.SystemCertPool()
	if err != nil || roots == nil {
		roots = x509.NewCertPool()
	}

	if !roots.AppendCertsFromPEM(pem) {
		panic("Invalid CA bundle")
	}

	client := &http.Client{
		Timeout: 10 * time.Second,
		Transport: &http.Transport{
			TLSClientConfig: &tls.Config{
				RootCAs:    roots,
				MinVersion: tls.VersionTLS12,
			},
		},
		CheckRedirect: func(
			req *http.Request,
			via []*http.Request,
		) error {
			return http.ErrUseLastResponse
		},
	}

	resp, err := client.Get(os.Args[2])
	if err != nil {
		fmt.Fprintln(os.Stderr, "FAIL:", err)
		os.Exit(1)
	}

	defer resp.Body.Close()
	_, _ = io.Copy(io.Discard, resp.Body)

	fmt.Println("PASS: Go TLS verification")
	fmt.Println("HTTP Status:", resp.StatusCode)
	fmt.Println("TLS Version:", resp.TLS.Version)
	fmt.Println("Verified Chains:", len(resp.TLS.VerifiedChains))
}
