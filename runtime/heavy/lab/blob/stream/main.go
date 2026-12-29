// Compare staged and pipelined transfer, bounded decompression and verification.
// Neither path interprets tar entries. All files stay private until deletion.
package main

import (
	"compress/gzip"
	"crypto/sha256"
	"fmt"
	"io"
	"net/http"
	"os"
	"time"
)

func trial(endpoint, digest string, pipeline bool) (string, error) {
	dir, err := os.MkdirTemp("/work", "layer-")
	if err != nil {
		return "", err
	}
	defer os.RemoveAll(dir)
	raw, err := os.CreateTemp(dir, "blob")
	if err != nil {
		return "", err
	}
	defer raw.Close()
	out, err := os.CreateTemp(dir, "plain")
	if err != nil {
		return "", err
	}
	defer out.Close()
	tr := http.DefaultTransport.(*http.Transport).Clone()
	tr.DisableCompression = true
	defer tr.CloseIdleConnections()
	client := http.Client{Transport: tr, Timeout: 60 * time.Second}
	start := time.Now()
	r, err := client.Get(endpoint)
	if err != nil {
		return "", err
	}
	defer r.Body.Close()
	if r.StatusCode != 200 || r.ContentLength <= 0 || r.ContentLength > 256<<20 {
		return "", fmt.Errorf("unexpected status or size: %d %d", r.StatusCode, r.ContentLength)
	}
	compressed := sha256.New()
	body := io.TeeReader(io.LimitReader(r.Body, r.ContentLength), io.MultiWriter(compressed, raw))
	verify := func() error {
		if fmt.Sprintf("sha256:%x", compressed.Sum(nil)) != digest {
			return fmt.Errorf("blob mismatch")
		}
		return nil
	}
	if !pipeline {
		if _, err = io.Copy(io.Discard, body); err != nil {
			return "", err
		}
		if err = verify(); err != nil {
			return "", err
		}
		if _, err = raw.Seek(0, io.SeekStart); err != nil {
			return "", err
		}
		body = raw
	}
	gz, err := gzip.NewReader(body)
	if err != nil {
		return "", err
	}
	defer gz.Close()
	plain := sha256.New()
	n, err := io.Copy(io.MultiWriter(out, plain), io.LimitReader(gz, (512<<20)+1))
	if err != nil {
		return "", err
	}
	if n > 512<<20 {
		return "", fmt.Errorf("output too large")
	}
	if pipeline {
		if err = verify(); err != nil {
			return "", err
		}
	}
	if err = raw.Sync(); err != nil {
		return "", err
	}
	if err = out.Sync(); err != nil {
		return "", err
	}
	fmt.Printf("TRANSFER pipeline=%t seconds=%.3f bytes=%d plain=%d verified=true\n", pipeline, time.Since(start).Seconds(), r.ContentLength, n)
	return fmt.Sprintf("%x", plain.Sum(nil)), nil
}

func main() {
	var expected string
	for _, pipeline := range []bool{false, true, true, false, false, true, true, false} {
		result, err := trial(os.Args[1], os.Args[2], pipeline)
		if err != nil {
			panic(err)
		}
		if expected != "" && result != expected {
			panic("output mismatch")
		}
		expected = result
	}
	fmt.Println("PLAIN_SHA256", expected)
}
