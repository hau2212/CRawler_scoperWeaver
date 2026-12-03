package server

import (
	"fmt"
	"log"
	"strings"
)

const crawlTaskPrefix = "[ARTEX-MANAGED-CRAWL:"

func crawlTaskDescription(
	sessionID string,
	description string,
) string {
	return crawlTaskPrefix + sessionID + "]\n" +
		description
}

func managedCrawlSessionID(
	description string,
) (string, bool, error) {

	if !strings.HasPrefix(
		description, crawlTaskPrefix,
	) {
		return "", false, nil
	}

	raw := strings.TrimPrefix(
		description, crawlTaskPrefix,
	)

	sessionID, _, found := strings.Cut(raw, "]")

	if !found || !crawlIdentifier.MatchString(sessionID) {
		return "", true, fmt.Errorf(
			"invalid managed crawl marker",
		)
	}

	return sessionID, true, nil
}

func (s *Server) crawlRuntimeReady(t *Task) bool {
	if t == nil {
		return false
	}

	sessionID, managed, err :=
		managedCrawlSessionID(t.Description)

	if err != nil {
		return false
	}

	if !managed {
		return true
	}

	binding, err := resolveCrawlBinding(
		s.m.dir, t.ID,
	)

	if err == nil && binding.SessionID != sessionID {
		err = fmt.Errorf("task session mismatch")
	}

	if err == nil {
		err = checkCrawlProxyCached(*binding)
	}

	if err != nil {
		log.Printf(
			"[crawl] task=%s admission rejected: %v",
			t.ID, err,
		)

		return false
	}

	return true
}
