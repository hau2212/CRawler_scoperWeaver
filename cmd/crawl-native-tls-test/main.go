package main

import (
	"log"
	"os"

	mproxy "github.com/lqqyt2423/go-mitmproxy/proxy"
)

func main() {

	addr := os.Getenv("TEST_PROXY_ADDR")
	if addr == "" {
		addr = "127.0.0.1:18888"
	}

	caDir := os.Getenv("TEST_PROXY_CA_DIR")
	if caDir == "" {
		log.Fatal("Missing TEST_PROXY_CA_DIR")
	}

	p, err := mproxy.NewProxy(&mproxy.Options{
		Addr:        addr,
		SslInsecure: false,
		CaRootPath:  caDir,
	})

	if err != nil {
		log.Fatal(err)
	}

	log.Println("Native TLS test proxy:", addr)

	log.Fatal(p.Start())
}
