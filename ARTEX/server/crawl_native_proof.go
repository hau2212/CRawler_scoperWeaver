package server

import "github.com/Autumn-27/artex/traffic"

func crawlNativeProofResolver(dir string) traffic.CrawlProofResolver {
	return func(id, origin string) (traffic.CrawlProofIdentity, []byte, error) {
		binding, session, key, err := resolveCrawlProofIdentity(dir, id, origin)
		if err != nil {
			return traffic.CrawlProofIdentity{}, nil, err
		}
		return traffic.CrawlProofIdentity{ProjectID: binding.ProjectID, TaskID: binding.TaskID, SessionID: binding.SessionID, AccountTag: binding.AccountTag, RoleTag: binding.RoleTag, ProxyPort: session.ProxyPort, TargetOrigin: origin}, key, nil
	}
}
