package agent

type CrawlRuntime struct {
	ProxyURL  string
	SessionID string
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

func buildCrawlEnv(
	base []string,
	runtime *CrawlRuntime,
) []string {

	env := append([]string(nil), base...)

	if runtime == nil {
		return env
	}

	return append(env,
		"ARTEX_CRAWL_PROXY="+runtime.ProxyURL,
		"ARTEX_CRAWL_SESSION="+runtime.SessionID,
	)
}

func (w *Worker) crawlBashEnv(workerSession string) []string {
	base := proxyEnv(w.proxyAddr, w.proxyCACert)

	if w.crawlRuntime == nil {
		return buildCrawlEnv(base, nil)
	}

	runtime := *w.crawlRuntime
	runtime.SessionID += "-" + workerSession

	return buildCrawlEnv(base, &runtime)
}
