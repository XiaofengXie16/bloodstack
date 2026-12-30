package main

import (
	"bufio"
	"fmt"
	"log"
	"os"
	"os/exec"
	"strings"
	"syscall"
	"time"
)

// The shared builder: one BuildKit daemon that clients on the Mac reach over vsock.
const (
	portBuildKit = 2378
	buildSocket  = "/run/buildkit/buildkitd.sock"
	buildStore   = "/var/lib/buildkit"
	sysSyncfs    = 267 // linux/arm64
)

type builder struct {
	daemon *exec.Cmd
	gone   chan struct{}
}

// serveBuilds runs until the Mac asks for a shutdown or BuildKit dies. The init script then stops the VM.
func serveBuilds(command []string) {
	b := &builder{daemon: exec.Command(command[0], command[1:]...), gone: make(chan struct{})}
	output, err := os.Create("/work/daemon.log")
	if err != nil {
		log.Fatal(err)
	}
	b.daemon.Stdout, b.daemon.Stderr = output, output
	if err := b.daemon.Start(); err != nil {
		log.Fatal(err)
	}
	go serveVsock(portBuildKit, func(c *vconn) { forwardWhenReady(buildSocket, c) })
	go serveVsock(portControl, b.control)
	go serveVsock(portLayers, sendLayer)
	b.daemon.Wait()
	close(b.gone)
	time.Sleep(100 * time.Millisecond) // A requested shutdown exits first.
	if text, err := exec.Command("tail", "-20", "/work/daemon.log").Output(); err == nil {
		os.Stdout.Write(text)
	}
	os.Exit(1)
}

// Every line from the Mac is answered, so it can tell a busy guest from a dead one.
func (b *builder) control(c *vconn) {
	defer c.Close()
	lines := bufio.NewScanner(c)
	for lines.Scan() {
		f := strings.Fields(lines.Text())
		switch {
		case len(f) == 1 && f[0] == "SHUTDOWN":
			b.daemon.Process.Signal(syscall.SIGTERM)
			select {
			case <-b.gone:
			case <-time.After(8 * time.Second):
				b.daemon.Process.Kill()
			}
			os.Exit(0)
		case len(f) == 2 && f[0] == "TIME":
			setClock(f[1])
			fmt.Fprintln(c, "ALIVE")
		case len(f) == 2 && f[0] == "CHECK":
			if err := checkStore(); err != nil {
				fmt.Fprintln(c, "BROKEN", err)
			} else {
				fmt.Fprintln(c, "GOOD", f[1])
			}
		}
	}
}

// checkStore makes finished builds survive a crash and finds out whether the disk still accepts writes.
// After an I/O error, for example on a full Mac, ext4 stays read-only until the next boot.
func checkStore() error {
	path := buildStore + "/.probe"
	file, err := os.Create(path)
	if err != nil {
		return err
	}
	defer os.Remove(path)
	defer file.Close()
	if _, err := file.Write(make([]byte, 4096)); err != nil {
		return err
	}
	if err := file.Sync(); err != nil {
		return err
	}
	if _, _, e := syscall.Syscall(sysSyncfs, file.Fd(), 0, 0); e != 0 {
		return e
	}
	return nil
}
