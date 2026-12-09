package traffic

import (
	"crypto/tls"
	"net/http"
	"net/http/httptest"
)

func newVerifiedTLSTestServer(
	handler http.Handler,
) *httptest.Server {

	cert, err := tls.LoadX509KeyPair(
		"testdata/tls/localhost.crt",
		"testdata/tls/localhost.key",
	)
	if err != nil {
		panic(err)
	}

	srv := httptest.NewUnstartedServer(handler)

	srv.TLS = &tls.Config{
		Certificates: []tls.Certificate{cert},
		MinVersion:   tls.VersionTLS12,
	}

	srv.StartTLS()

	return srv
}
