package server

import "testing"

func TestCrawlProxyIdentity(t *testing.T) {
	session := CrawlSession{
		SessionID:  "session-admin",
		ProjectID:  "PRJ-001",
		AccountTag: "admin01",
		RoleTag:    "admin",
		ProxyPort:  8081,
		ProxyURL:   "http://host.docker.internal:8081",
		TargetURL:  "http://host.docker.internal:5000",
		PID:        1001,
	}

	binding := session.ToBinding("10")

	if err := validateProxyIdentity(
		binding, session,
	); err != nil {
		t.Fatal(err)
	}

	tests := map[string]func(*CrawlSession){
		"wrong_session": func(s *CrawlSession) {
			s.SessionID = "new-session"
		},
		"wrong_account": func(s *CrawlSession) {
			s.AccountTag = "user01"
		},
		"wrong_role": func(s *CrawlSession) {
			s.RoleTag = "user"
		},
		"wrong_project": func(s *CrawlSession) {
			s.ProjectID = "PRJ-002"
		},
		"wrong_port": func(s *CrawlSession) {
			s.ProxyPort = 8082
			s.ProxyURL = "http://host.docker.internal:8082"
		},
	}

	for name, modify := range tests {
		t.Run(name, func(t *testing.T) {
			identity := session
			modify(&identity)

			if err := validateProxyIdentity(
				binding, identity,
			); err == nil {
				t.Fatal("incorrect identity accepted")
			}
		})
	}
}
