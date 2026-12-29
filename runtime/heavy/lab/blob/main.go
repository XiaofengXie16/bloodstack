// Benchmark transfers of a public, immutable HTTPS object. No image is executed.
package main

import (
	"context"
	"crypto/sha256"

	"fmt"
	"io"
	"net/http"

	"os"
	"regexp"
	"strconv"
	"sync"
	"time"
)

func fetch(ctx context.Context, endpoint string, size int, n int) ([]byte, error) {
	if size < 1 || size > 256<<20 || n < 1 || n > 4 || size < n {
		return nil, fmt.Errorf("unsupported size or parallelism")
	}
	client := &http.Client{Timeout: 45 * time.Second, CheckRedirect: func(r *http.Request, via []*http.Request) error {
		if len(via) > 5 || r.URL.Scheme != "https" {
			return fmt.Errorf("invalid redirect")
		}

		return nil
	}}
	out := make([]byte, size)
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	var wg sync.WaitGroup
	var once sync.Once
	var failure error
	part := func(a, b int) error {
		r, err := http.NewRequestWithContext(ctx, "GET", endpoint, nil)
		if err != nil {
			return err
		}

		r.Header.Set("Accept-Encoding", "identity")
		if n > 1 {
			r.Header.Set("Range", fmt.Sprintf("bytes=%d-%d", a, b-1))
		}
		transport := http.DefaultTransport.(*http.Transport).Clone()
		defer transport.CloseIdleConnections()
		conn := *client
		conn.Transport = transport
		response, err := conn.Do(r)
		if err != nil {
			return fmt.Errorf("connection failed")
		}
		defer response.Body.Close()
		if n > 1 {
			want := fmt.Sprintf("bytes %d-%d/%d", a, b-1, size)
			if response.StatusCode != 206 || response.Header.Get("Content-Range") != want {
				return fmt.Errorf("range unsupported or invalid: HTTP %d", response.StatusCode)
			}
		} else if response.StatusCode != 200 {
			return fmt.Errorf("HTTP %d", response.StatusCode)
		}
		if _, err = io.ReadFull(response.Body, out[a:b]); err != nil {
			return err
		}
		if _, err = response.Body.Read(make([]byte, 1)); err != io.EOF {
			return fmt.Errorf("unexpected extra bytes")
		}
		return nil
	}
	for i := 0; i < n; i++ {
		wg.Add(1)
		go func(i int) {
			defer wg.Done()
			if err := part(i*size/n, (i+1)*size/n); err != nil {
				once.Do(func() { failure = err; cancel() })
			}
		}(i)
	}
	wg.Wait()
	if failure != nil {
		return nil, failure
	}
	return out, nil
}
func main() {
	if len(os.Args) != 3 || !regexp.MustCompile("^https://[a-zA-Z0-9./_-]+$").MatchString(os.Args[1]) || !regexp.MustCompile("^sha256:[a-f0-9]{64}$").MatchString(os.Args[2]) {
		panic("expected URL and sha256:digest")
	}
	endpoint, digest := os.Args[1], os.Args[2]
	c := &http.Client{Timeout: 15 * time.Second}
	response, err := c.Head(endpoint)
	if err != nil {
		panic("blob metadata request failed")
	}
	response.Body.Close()
	size, err := strconv.Atoi(response.Header.Get("Content-Length"))
	if response.StatusCode != 200 || err != nil {
		panic("missing blob size")
	}
	fmt.Println("BYTES", size)
	for _, n := range []int{1, 4, 4, 1, 1, 4} {
		http.DefaultTransport.(*http.Transport).CloseIdleConnections()
		start := time.Now()
		data, err := fetch(context.Background(), endpoint, size, n)
		if err != nil {
			fmt.Println("FAIL", n, err)
			os.Exit(1)
		}
		elapsed := time.Since(start)
		if fmt.Sprintf("sha256:%x", sha256.Sum256(data)) != digest {
			panic("digest mismatch")
		}
		fmt.Printf("TRANSFER streams=%d seconds=%.3f verified=true\n", n, elapsed.Seconds())
	}
}
