package crawlscope

import "fmt"

// ResolvePolicy builds a request policy for an enabled project.
func (c *Config) ResolvePolicy(
	projectID string,
) (RequestPolicy, error) {

	project, err := c.ResolveProject(projectID)

	if err != nil {
		return RequestPolicy{}, err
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
	}, nil
}
