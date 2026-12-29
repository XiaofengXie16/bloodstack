// Measure public endpoint connection phases without credentials or cached connections.
package main

import (
	"crypto/tls"
	"fmt"
	"net/http"
	"net/http/httptrace"
	"time"
)

func main() {
	for _, host := range []string{"registry-1.docker.io/v2/", "auth.docker.io/", "registry.npmjs.org/", "proxy.golang.org/"} {
		start := time.Now()
		event := func(name string) { fmt.Printf("%s %s %dms\n", host, name, time.Since(start).Milliseconds()) }
		trace := &httptrace.ClientTrace{
			DNSDone: func(i httptrace.DNSDoneInfo) { event(fmt.Sprintf("DNS(%d)", len(i.Addrs))) },
			ConnectDone: func(_, _ string, e error) {
				if e == nil {
					event("TCP")
				}
			},
			TLSHandshakeDone: func(_ tls.ConnectionState, e error) {
				if e == nil {
					event("TLS")
				}
			},
			GotFirstResponseByte: func() { event("TTFB") }}
		req, _ := http.NewRequest("GET", "https://"+host, nil)
		req = req.WithContext(httptrace.WithClientTrace(req.Context(), trace))
		client := http.Client{Timeout: 12 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
		resp, err := client.Do(req)
		if err != nil {
			fmt.Println(err)
			continue
		}
		resp.Body.Close()
	}
}
