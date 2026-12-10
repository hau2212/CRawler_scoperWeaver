package main

import (
	"encoding/json"
	"fmt"
	"os"

	"github.com/Autumn-27/artex/internal/crawlscope"
)

func main() {

	if len(os.Args) != 3 {
		fmt.Fprintln(os.Stderr,
			"Usage: crawlscope-check <config> <project-id>")
		os.Exit(1)
	}

	cfg, err := crawlscope.LoadConfig(os.Args[1])
	if err != nil {
		fmt.Fprintln(os.Stderr, "FAIL:", err)
		os.Exit(1)
	}

	project, err := cfg.ResolveProject(os.Args[2])
	if err != nil {
		fmt.Fprintln(os.Stderr, "FAIL:", err)
		os.Exit(1)
	}

	policy, err := cfg.ResolvePolicy(os.Args[2])
	if err != nil {
		fmt.Fprintln(os.Stderr, "FAIL:", err)
		os.Exit(1)
	}

	if !policy.Allows("GET", project.TargetURL) {
		fmt.Fprintln(os.Stderr, "FAIL: Target rejected")
		os.Exit(1)
	}

	result := map[string]any{
		"project_id":         os.Args[2],
		"target_url":         project.TargetURL,
		"allowed_origins":    policy.AllowedOrigins,
		"allowed_methods":    policy.AllowedMethods,
		"allowed_post_paths": policy.AllowedPostPaths,
		"write_policy":       policy.WritePolicy,
	}

	if err := json.NewEncoder(os.Stdout).Encode(result); err != nil {
		fmt.Fprintln(os.Stderr, "FAIL:", err)
		os.Exit(1)
	}
}
