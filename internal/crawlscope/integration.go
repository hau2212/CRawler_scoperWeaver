package crawlscope

import (
	"fmt"
	"os"
)

const (
	WritePolicyReadOnly = "read_only"
	WritePolicyLabFull  = "lab_full"

	// LabWritesEnv must be "1" in the process that resolves a lab_full
	// project (the ARTEX server and the operator's scope checker), so a
	// projects.json edit alone never enables writes.
	LabWritesEnv = "ARTEX_CRAWL_LAB_WRITES"
)

// LabMethods are the methods a lab_full project forwards.
var LabMethods = []string{
	"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS",
}

// ResolvePolicy builds a request policy for an enabled project.
func (c *Config) ResolvePolicy(
	projectID string,
) (RequestPolicy, error) {

	project, err := c.ResolveProject(projectID)

	if err != nil {
		return RequestPolicy{}, err
	}

	if project.WritePolicy == WritePolicyLabFull {
		if os.Getenv(LabWritesEnv) != "1" {
			return RequestPolicy{}, fmt.Errorf(
				"lab_full write policy requires %s=1", LabWritesEnv,
			)
		}

		return RequestPolicy{
			AllowedOrigins: append(
				[]string(nil),
				project.AllowedOrigins...,
			),
			AllowedMethods: append(
				[]string(nil),
				LabMethods...,
			),
			AllowedPostPaths: append(
				[]string(nil),
				project.AllowedPostPaths...,
			),
			WritePolicy: WritePolicyLabFull,
		}, nil
	}

	methods := project.AllowedMethods

	if len(methods) == 0 {
		methods = c.Defaults.AllowedMethods
	}

	if len(methods) == 0 {
		return RequestPolicy{},
			fmt.Errorf("empty request policy")
	}

	for _, method := range methods {
		switch method {
		case "GET", "HEAD", "POST":
		default:
			return RequestPolicy{},
				fmt.Errorf("unsupported request method")
		}
	}

	return RequestPolicy{
		AllowedOrigins: append(
			[]string(nil),
			project.AllowedOrigins...,
		),
		AllowedMethods: append(
			[]string(nil),
			methods...,
		),
		AllowedPostPaths: append(
			[]string(nil),
			project.AllowedPostPaths...,
		),
		WritePolicy: WritePolicyReadOnly,
	}, nil
}
