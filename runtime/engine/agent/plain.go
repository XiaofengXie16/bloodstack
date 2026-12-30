package main

import (
	"io/fs"
	"path/filepath"
	"runtime"
	"sync"
	"sync/atomic"
	"syscall"
)

// plain reports whether no file below root needs overlayfs's metacopy or redirect_dir to be read.
// Volumes count too, because a nested Docker or Kubernetes keeps its layers there.
func plain(root string) bool {
	var marked atomic.Bool
	check := func(path string, d fs.DirEntry, err error) error {
		name := "trusted.overlay.metacopy"
		if err == nil && d.IsDir() {
			name = "trusted.overlay.redirect"
		} else if err == nil && !d.Type().IsRegular() {
			return nil
		}
		if err == nil {
			_, err = syscall.Getxattr(path, name, nil) // A mark can be empty, so only a missing one says no.
		}
		if err != syscall.ENODATA {
			marked.Store(true)
		}
		if marked.Load() {
			return fs.SkipAll
		}
		return nil
	}
	// Every layer and every volume is a folder two levels down. Search them on all cores.
	var wait sync.WaitGroup
	free := make(chan bool, 2*runtime.NumCPU())
	filepath.WalkDir(root, func(path string, d fs.DirEntry, err error) error {
		if up, _ := filepath.Rel(root, path); err != nil || !d.IsDir() || filepath.Dir(up) == "." {
			return check(path, d, err)
		}
		free <- true
		wait.Add(1)
		go func() {
			defer func() { <-free; wait.Done() }()
			filepath.WalkDir(path, check)
		}()
		return fs.SkipDir
	})
	wait.Wait()
	return !marked.Load()
}
