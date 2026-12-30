package main

import (
	"io/fs"
	"path/filepath"
	"syscall"
)

// plain reports whether no file below root needs overlayfs's metacopy or redirect_dir to be read.
// Volumes count too, because a nested Docker or Kubernetes keeps its layers there.
func plain(root string) bool {
	return filepath.WalkDir(root, func(path string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if !d.IsDir() && !d.Type().IsRegular() {
			return nil
		}
		for _, name := range []string{"trusted.overlay.metacopy", "trusted.overlay.redirect"} {
			// A mark can be empty, so only the missing mark says no.
			if _, err := syscall.Getxattr(path, name, nil); err != syscall.ENODATA {
				return fs.ErrExist
			}
		}
		return nil
	}) == nil
}
