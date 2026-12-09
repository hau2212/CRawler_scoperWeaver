package server

import (
	"testing"

	"github.com/Autumn-27/artex/internal/crawlscope"
)

func TestCrawlDynamicProjectPolicy(t *testing.T) {

	cfg := &crawlscope.Config{
		Defaults: crawlscope.Defaults{
			AllowedMethods: []string{"GET", "HEAD"},
		},
		Projects: map[string]crawlscope.Project{
			"project_a": {
				Enabled:   true,
				TargetURL: "https://a.example.test",
				AllowedOrigins: []string{
					"https://a.example.test",
				},
			},
			"project_b": {
				Enabled:   true,
				TargetURL: "https://b.example.test",
				AllowedOrigins: []string{
					"https://b.example.test",
				},
			},
		},
	}

	tests := []struct {
		name    string
		project string
		target  string
		want    bool
	}{
		{
			"project A approved",
			"project_a",
			"https://a.example.test",
			true,
		},
		{
			"project B approved",
			"project_b",
			"https://b.example.test",
			true,
		},
		{
			"cross project rejected",
			"project_a",
			"https://b.example.test",
			false,
		},
		{
			"unknown project rejected",
			"unknown",
			"https://a.example.test",
			false,
		},
		{
			"unknown domain rejected",
			"project_a",
			"https://outside.example.test",
			false,
		},
		{
			"protocol mismatch rejected",
			"project_a",
			"http://a.example.test",
			false,
		},
		{
			"credentials rejected",
			"project_a",
			"https://user@a.example.test",
			false,
		},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {

			b := CrawlBinding{
				ProjectID: tc.project,
				TargetURL: tc.target,
			}

			got := b.ValidateProjectScope(cfg) == nil

			if got != tc.want {
				t.Errorf(
					"got=%v want=%v",
					got, tc.want,
				)
			}
		})
	}
}
