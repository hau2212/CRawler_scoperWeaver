package agent

type CrawlRuntime struct {
	ProxyURL          string
	SessionID         string
	ProxyAuthRequired bool
	ProxyPassword     string
}

func (w *Worker) SetCrawlRuntime(
	proxyURL string,
	sessionID string,
) {
	w.crawlRuntime = &CrawlRuntime{
		ProxyURL:  proxyURL,
		SessionID: sessionID,
	}
}

// SetCrawlProxyAuth marks the managed route as requiring authentication even
// when credential lookup fails. The browser setup then refuses to open.
func (w *Worker) SetCrawlProxyAuth(password string) {
	if w.crawlRuntime != nil {
		w.crawlRuntime.ProxyAuthRequired = true
		w.crawlRuntime.ProxyPassword = password
	}
}

func buildCrawlEnv(
	base []string,
	runtime *CrawlRuntime,
) []string {

	env := append([]string(nil), base...)

	if runtime == nil {
		return env
	}

	env = append(env,
		"ARTEX_CRAWL_PROXY="+runtime.ProxyURL,
		"ARTEX_CRAWL_SESSION="+runtime.SessionID,
	)
	if runtime.ProxyAuthRequired {
		env = append(env, "ARTEX_CRAWL_PROXY_AUTH_REQUIRED=1", "ARTEX_CRAWL_PROXY_PASSWORD="+runtime.ProxyPassword)
	}
	return env
}

func (w *Worker) crawlBashEnv(workerSession string) []string {
	if w.crawlRuntime == nil {
		return buildCrawlEnv(proxyEnv(w.proxyAddr, w.proxyCACert), nil)
	}

	runtime := *w.crawlRuntime
	runtime.SessionID += "-" + workerSession

	// The managed local HTTP proxy is the default route for Bash subprocesses
	// as well as Playwright. Do not attach the native proxy's pace marker.
	// This is configuration, not enforcement: an executor can override its env.
	base := proxyEnv(runtime.ProxyURL, "")
	base = append(base, "NO_PROXY=", "no_proxy=")
	return buildCrawlEnv(base, &runtime)
}
