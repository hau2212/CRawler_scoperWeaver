package apiinventory

import "testing"

func TestDynamicInventoryOriginV7(t *testing.T) {
	tests := []struct {
		name   string
		origin string
		target string
		valid  bool
	}{
		{
			"HTTPS lab",
			"https://host.docker.internal:5443",
			"https://host.docker.internal:5443/api/products",
			true,
		},
		{
			"HTTPS domain",
			"https://app.example.test",
			"https://app.example.test/api/users",
			true,
		},
		{
			"HTTPS custom port",
			"https://app.example.test:8443",
			"https://app.example.test:8443/api/users",
			true,
		},
		{
			"HTTP regression",
			"http://host.docker.internal:5000",
			"http://host.docker.internal:5000/api/products",
			true,
		},
		{
			"Reject different domain",
			"https://app.example.test",
			"https://other.example.test/api/users",
			false,
		},
		{
			"Reject different port",
			"https://app.example.test:8443",
			"https://app.example.test:9443/api/users",
			false,
		},
		{
			"Reject protocol downgrade",
			"https://app.example.test",
			"http://app.example.test/api/users",
			false,
		},
		{
			"Reject credentials in URL",
			"https://app.example.test",
			"https://user@app.example.test/api/users",
			false,
		},
	}

	for _, tc := range tests {
		t.Run(tc.name, func(t *testing.T) {
			in := Input{
				TrafficID:   "test-v7",
				URL:         tc.target,
				Method:      "GET",
				Status:      200,
				ContentType: "application/json",
				Owner: Ownership{
					ProjectID:    "project_v7",
					TaskID:       "1",
					SessionID:    "session_v7",
					AccountTag:   "admin01",
					RoleTag:      "admin",
					ProxyPort:    8081,
					TargetOrigin: tc.origin,
				},
			}

			obs, err := BuildObservation(in)

			if tc.valid {
				if err != nil {
					t.Fatal(err)
				}

				if obs.Key.Origin != tc.origin {
					t.Fatalf(
						"origin mismatch: %s",
						obs.Key.Origin,
					)
				}
			} else if err == nil {
				t.Fatal("invalid origin accepted")
			}
		})
	}
}
