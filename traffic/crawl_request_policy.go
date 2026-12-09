package traffic

type CrawlRequestPolicy func(
	identity CrawlProofIdentity,
	method string,
	origin string,
	uri string,
) error

// Configure before starting the traffic recorder.
func (t *Traffic) SetCrawlRequestPolicy(
	policy CrawlRequestPolicy,
) {
	t.crawlRequestPolicy = policy
}
