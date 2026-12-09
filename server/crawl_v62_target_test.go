package server

import "testing"

func TestCrawlV62LabTargets(t *testing.T) {
	for _, v := range []string{"http://host.docker.internal:5000", "http://host.docker.internal:5100", "http://host.docker.internal:5199/"} {
		if !validCrawlLabTarget(v) {
			t.Errorf("valid origin rejected: %q", v)
		}
	}
	for _, v := range []string{"https://host.docker.internal:5100", "http://example.com:5100", "http://host.docker.internal:5001", "http://host.docker.internal:8788", "http://host.docker.internal:9200", "http://host.docker.internal:5200", "http://host.docker.internal:5100/login", "http://host.docker.internal:5100?", "http://host.docker.internal:5100#", "http://user@host.docker.internal:5100", "http://host.docker.internal:5100\n"} {
		if validCrawlLabTarget(v) {
			t.Errorf("invalid origin accepted: %q", v)
		}
	}
	s := CrawlSession{SessionID: "v62-session", ProjectID: "PRJ-V62", AccountTag: "test01", RoleTag: "viewer", ProxyPort: 8081, ProxyURL: "http://host.docker.internal:8081", TargetURL: "http://host.docker.internal:5100", PID: 123}
	if err := s.Validate(); err != nil {
		t.Fatal(err)
	}
	s.TargetURL = "http://host.docker.internal:5001"
	if err := s.Validate(); err == nil {
		t.Fatal("out-of-scope session accepted")
	}
}
