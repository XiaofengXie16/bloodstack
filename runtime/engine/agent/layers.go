package main

import (
	"encoding/binary"
	"io"
	"os"
	"strings"
	"syscall"
)

const (
	portLayers = 2379
	layerStore = buildStore + "/runc-overlayfs/content/blobs/sha256/"
)

// sendLayer answers a digest with the size and content of that finished file in BuildKit's store, or with size -1.
// The Mac checks what it gets. It uses BuildKit's own export if anything is missing here, so a wrong path is safe.
func sendLayer(c *vconn) {
	defer c.Close()
	line := make([]byte, 65)
	if _, err := io.ReadFull(c, line); err != nil {
		return
	}
	name, size := string(line[:64]), int64(-1)
	var file *os.File
	if line[64] == '\n' && strings.Trim(name, "0123456789abcdef") == "" {
		// An open file stays whole when BuildKit deletes it during the copy.
		if f, err := os.OpenFile(layerStore+name, os.O_RDONLY|syscall.O_NOFOLLOW, 0); err == nil {
			defer f.Close()
			if info, err := f.Stat(); err == nil && info.Mode().IsRegular() {
				file, size = f, info.Size()
			}
		}
	}
	if binary.Write(c, binary.BigEndian, size) == nil && file != nil {
		// Hide the other methods of both ends, which would choose a small buffer.
		io.CopyBuffer(struct{ io.Writer }{c}, struct{ io.Reader }{io.LimitReader(file, size)}, make([]byte, 1<<20))
	}
	c.Read(line[:1]) // The framework can lose queued data after a close, so the Mac hangs up first.
}
