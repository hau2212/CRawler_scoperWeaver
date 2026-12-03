package server

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strconv"
	"time"
)

const crawlIdentityURL = "http://artex-session.invalid/identity"

var crawlIdentityTransport = &http.Transport{
	Proxy: func(req *http.Request) (*url.URL, error) {
		raw, _ := req.Context().Value(crawlProxyContextKey{}).(string)

		if raw == "" {
			return nil, fmt.Errorf("missing crawl proxy")
		}

		return url.Parse(raw)
	},
	MaxIdleConns:        32,
	MaxIdleConnsPerHost: 4,
	IdleConnTimeout:     30 * time.Second,
}

type crawlProxyContextKey struct{}

func validateProxyIdentity(
	binding CrawlBinding,
	identity CrawlSession,
) error {
	if err := identity.Validate(); err != nil {
		return err
	}

	if identity.ToBinding(binding.TaskID) != binding {
		return fmt.Errorf("proxy session identity mismatch")
	}

	return nil
}

func checkCrawlProxyReachable(
	binding CrawlBinding,
) error {
	if err := binding.Validate(); err != nil {
		return err
	}

	proxyURL, err := url.Parse(binding.ProxyURL)
	if err != nil {
		return err
	}

	client := &http.Client{
		Transport: crawlIdentityTransport,
		Timeout:   5 * time.Second,
		CheckRedirect: func(
			req *http.Request,
			via []*http.Request,
		) error {
			return http.ErrUseLastResponse
		},
	}

	ctx := context.WithValue(
		context.Background(),
		crawlProxyContextKey{},
		proxyURL.String(),
	)

	req, err := http.NewRequestWithContext(
		ctx,
		http.MethodGet,
		crawlIdentityURL,
		nil,
	)

	if err != nil {
		return err
	}

	resp, err := client.Do(req)

	if err != nil {
		return fmt.Errorf(
			"proxy identity unavailable: %w", err,
		)
	}

	defer resp.Body.Close()

	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf(
			"proxy identity HTTP %d",
			resp.StatusCode,
		)
	}

	body, err := io.ReadAll(
		io.LimitReader(resp.Body, 16385),
	)

	if err != nil {
		return err
	}

	if len(body) > 16384 {
		return fmt.Errorf("proxy identity response too large")
	}

	var identity CrawlSession

	if err := json.Unmarshal(body, &identity); err != nil {
		return fmt.Errorf(
			"invalid proxy identity: %w", err,
		)
	}

	port, err := strconv.Atoi(proxyURL.Port())
	if err != nil || identity.ProxyPort != port {
		return fmt.Errorf("proxy identity port mismatch")
	}

	return validateProxyIdentity(binding, identity)
}
