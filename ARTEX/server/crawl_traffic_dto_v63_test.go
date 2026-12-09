package server

import (
	"encoding/json"
	"github.com/Autumn-27/artex/traffic"
	"testing"
)

func TestCrawlTrafficDTOOwnershipV63(t *testing.T) {
	rows := trafficDTOs([]traffic.ExchangeMeta{
		{ID: "managed", CrawlProjectID: "p1", CrawlTaskID: "13", CrawlSessionID: "s1", CrawlAccountTag: "alice", CrawlRoleTag: "user", CrawlProxyPort: 8081, CrawlTargetOrigin: "http://host.docker.internal:5101"},
		{ID: "legacy"},
	})
	raw, err := json.Marshal(rows)
	if err != nil {
		t.Fatal(err)
	}
	var out []map[string]any
	if err := json.Unmarshal(raw, &out); err != nil {
		t.Fatal(err)
	}
	if len(out) != 2 {
		t.Fatal("unexpected row count")
	}
	want := map[string]any{"crawl_project_id": "p1", "crawl_task_id": "13", "crawl_session_id": "s1", "crawl_account_tag": "alice", "crawl_role_tag": "user", "crawl_proxy_port": float64(8081), "crawl_target_origin": "http://host.docker.internal:5101"}
	for key, value := range want {
		if out[0][key] != value {
			t.Fatalf("DTO mismatch: %s", key)
		}
		if _, ok := out[1][key]; ok {
			t.Fatalf("legacy row has ownership: %s", key)
		}
	}
	if out[0]["id"] != "managed" || out[1]["id"] != "legacy" {
		t.Fatal("legacy DTO fields changed")
	}
	t.Log("PASS: operator JSON metadata and legacy compatibility")
}
