package server

import (
	"sync"
	"time"
)

const crawlIdentityTTL = 5 * time.Second
const crawlIdentityFailureTTL = 1 * time.Second

type crawlIdentityEntry struct {
	err       error
	expiresAt time.Time
}

type crawlIdentityFlight struct {
	done chan struct{}
	err  error
}

var crawlIdentityState = struct {
	sync.Mutex
	cache    map[CrawlBinding]crawlIdentityEntry
	inflight map[CrawlBinding]*crawlIdentityFlight
}{
	cache:    make(map[CrawlBinding]crawlIdentityEntry),
	inflight: make(map[CrawlBinding]*crawlIdentityFlight),
}

func checkCrawlProxyCached(binding CrawlBinding) error {
	if err := binding.Validate(); err != nil {
		return err
	}

	state := &crawlIdentityState

	state.Lock()

	now := time.Now()

	for key, entry := range state.cache {
		if !now.Before(entry.expiresAt) {
			delete(state.cache, key)
		}
	}

	if entry, ok := state.cache[binding]; ok {
		state.Unlock()
		return entry.err
	}

	if flight, ok := state.inflight[binding]; ok {
		state.Unlock()
		<-flight.done
		return flight.err
	}

	flight := &crawlIdentityFlight{
		done: make(chan struct{}),
	}

	state.inflight[binding] = flight
	state.Unlock()

	err := checkCrawlProxyReachable(binding)

	ttl := crawlIdentityTTL

	if err != nil {
		ttl = crawlIdentityFailureTTL
	}

	state.Lock()

	state.cache[binding] = crawlIdentityEntry{
		err:       err,
		expiresAt: time.Now().Add(ttl),
	}

	flight.err = err

	delete(state.inflight, binding)

	close(flight.done)

	state.Unlock()

	return err
}
