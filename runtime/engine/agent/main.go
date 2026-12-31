// Guest side of the BloodStack engine: relays the Docker API and published
// ports over vsock, reports listening ports, serves DNS and keeps the clock right.
package main

import (
	"bufio"
	"context"
	"encoding/binary"
	"encoding/json"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"os/exec"
	"sort"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"
	"unsafe"
)

const (
	dockerSocket = "/var/run/docker.sock"
	portDocker   = 2375
	portControl  = 2376
	portForward  = 2377
	dnsAddress   = "10.255.255.53:53"
)

type sockaddrVM struct {
	family, reserved uint16
	port, cid        uint32
	zero             [4]byte
}

// Go's net package has no vsock support, so accept with raw system calls.
func serveVsock(port uint32, handle func(*vconn)) {
	fd, err := syscall.Socket(40, syscall.SOCK_STREAM|syscall.SOCK_CLOEXEC, 0)
	if err != nil {
		log.Fatal(err)
	}
	addr := sockaddrVM{family: 40, port: port, cid: ^uint32(0)}
	if _, _, e := syscall.Syscall(syscall.SYS_BIND, uintptr(fd), uintptr(unsafe.Pointer(&addr)), unsafe.Sizeof(addr)); e != 0 {
		log.Fatal(e)
	}
	// Accepted sockets inherit this. The 256 KiB default stalls bulk transfers.
	for _, option := range []uintptr{2, 0} { // SO_VM_SOCKETS_BUFFER_MAX_SIZE, then _SIZE
		size := uint64(4 << 20)
		syscall.Syscall6(syscall.SYS_SETSOCKOPT, uintptr(fd), 40, option, uintptr(unsafe.Pointer(&size)), 8, 0)
	}
	if err := syscall.Listen(fd, 256); err != nil {
		log.Fatal(err)
	}
	for {
		var peer sockaddrVM
		size := uint32(unsafe.Sizeof(peer))
		c, _, e := syscall.Syscall6(syscall.SYS_ACCEPT4, uintptr(fd), uintptr(unsafe.Pointer(&peer)), uintptr(unsafe.Pointer(&size)), syscall.SOCK_CLOEXEC|syscall.SOCK_NONBLOCK, 0, 0)
		if e != 0 {
			if e == syscall.EINTR || e == syscall.ECONNABORTED {
				continue
			}
			log.Fatal(e)
		}
		if peer.cid != 2 { // Only the Mac may connect, never a container.
			syscall.Close(int(c))
			continue
		}
		go handle(&vconn{os.NewFile(c, "vsock")})
	}
}

type vconn struct{ *os.File }

type stream interface {
	io.ReadWriteCloser
	CloseWrite() error
}

func join(first, second func()) {
	var wg sync.WaitGroup
	for _, f := range []func(){first, second} {
		wg.Add(1)
		go func() { defer wg.Done(); f() }()
	}
	wg.Wait()
}

func splice(a, b stream) {
	join(func() { io.Copy(a, b); a.CloseWrite() }, func() { io.Copy(b, a); b.CloseWrite() })
	a.Close()
	b.Close()
}

const chunk = 256 << 10

// Virtualization.framework can lose a vsock shutdown while data is still queued,
// so end of stream travels in band: a big-endian length before each chunk, zero at the end.
func relay(v *vconn, app stream) {
	join(func() {
		buf := make([]byte, 4+chunk)
		for {
			n, err := app.Read(buf[4:])
			if n > 0 {
				binary.BigEndian.PutUint32(buf, uint32(n))
				if _, e := v.Write(buf[:4+n]); e != nil {
					app.Close()
					return
				}
			}
			if err != nil {
				v.Write([]byte{0, 0, 0, 0})
				return
			}
		}
	}, func() {
		defer app.CloseWrite()
		in := bufio.NewReaderSize(v, chunk)
		buf := make([]byte, chunk)
		for {
			var head [4]byte
			if _, err := io.ReadFull(in, head[:]); err != nil {
				app.Close() // The Mac side vanished.
				return
			}
			left := int(binary.BigEndian.Uint32(head[:]))
			if left == 0 {
				return
			}
			for left > 0 {
				n, err := in.Read(buf[:min(left, chunk)])
				if err != nil {
					app.Close()
					return
				}
				left -= n
				if _, err := app.Write(buf[:n]); err != nil {
					// Keep draining so the other direction can finish.
					io.Copy(io.Discard, in)
					return
				}
			}
		}
	})
	v.Close()
	app.Close()
}

func forward(network, address string, c *vconn) {
	target, err := net.Dial(network, address)
	if err != nil {
		c.Close()
		return
	}
	relay(c, target.(stream))
}

// The Mac may connect while the daemon is still starting.
func forwardWhenReady(socket string, c *vconn) {
	for range 4000 {
		if target, err := net.Dial("unix", socket); err == nil {
			relay(c, target.(stream))
			return
		}
		time.Sleep(5 * time.Millisecond)
	}
	c.Close()
}

// One byte at a time, because the rest of the stream belongs to the application.
func readLine(r io.Reader) string {
	var line []byte
	b := make([]byte, 1)
	for len(line) < 64 {
		if _, err := r.Read(b); err != nil || b[0] == '\n' {
			break
		}
		line = append(line, b[0])
	}
	return string(line)
}

var docker = http.Client{Transport: &http.Transport{DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
	return (&net.Dialer{}).DialContext(ctx, "unix", dockerSocket)
}}}

// Published port to container address, so forwarding can skip docker-proxy.
var routes sync.Map

func dialPort(port uint64, c *vconn) {
	if address, ok := routes.Load(int(port)); ok {
		if target, err := net.DialTimeout("tcp", address.(string), 300*time.Millisecond); err == nil {
			relay(c, target.(stream))
			return
		}
	}
	forward("tcp", fmt.Sprintf("127.0.0.1:%d", port), c)
}

func ports() (string, error) {
	resp, err := docker.Get("http://docker/containers/json")
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	var list []struct {
		Ports []struct {
			PublicPort, PrivatePort int
			Type                    string
		}
		NetworkSettings struct {
			Networks map[string]struct{ IPAddress string }
		}
	}
	if err := json.NewDecoder(resp.Body).Decode(&list); err != nil {
		return "", err
	}
	seen := map[int]bool{}
	for _, c := range list {
		ip := ""
		for _, n := range c.NetworkSettings.Networks {
			if n.IPAddress != "" {
				ip = n.IPAddress
			}
		}
		for _, p := range c.Ports {
			if p.PublicPort > 0 && p.Type == "tcp" {
				seen[p.PublicPort] = true
				if ip != "" {
					routes.Store(p.PublicPort, net.JoinHostPort(ip, strconv.Itoa(p.PrivatePort)))
				}
			}
		}
	}
	var all []int
	for p := range seen {
		all = append(all, p)
	}
	sort.Ints(all)
	routes.Range(func(k, _ any) bool {
		if !seen[k.(int)] {
			routes.Delete(k)
		}
		return true
	})
	return strings.TrimSpace(fmt.Sprintf("STATE %d %s", len(list), strings.Trim(fmt.Sprint(all), "[]"))), nil
}

var clockSet bool

func setClock(text string) {
	ns, err := strconv.ParseInt(text, 10, 64)
	if err != nil {
		return
	}
	behind := time.Until(time.Unix(0, ns))
	if behind.Abs() > time.Second {
		tv := syscall.NsecToTimeval(ns)
		syscall.Settimeofday(&tv)
	}
	if clockSet {
		keepAddress(behind > time.Second)
	}
	clockSet = true
}

// macOS gives an address for an hour, and later perhaps to another VM. udhcpc renews it after half an hour,
// but its timer stands still while the Mac sleeps, so renew after every sleep. Open connections survive that.
// If the address was lost, macOS does not answer, and udhcpc asks for another one after 12 seconds.
func keepAddress(slept bool) {
	const pidfile = "/run/udhcpc.pid"
	text, _ := os.ReadFile(pidfile)
	pid, _ := strconv.Atoi(strings.TrimSpace(string(text)))
	name, _ := os.ReadFile(fmt.Sprintf("/proc/%d/comm", pid))
	if string(name) != "udhcpc\n" { // It died. Another process may have its number now.
		go exec.Command("udhcpc", "-b", "-p", pidfile, "-i", "eth0").Run()
	} else if slept {
		syscall.Kill(pid, syscall.SIGUSR1)
	}
}

// Control channel: the host sends the time or a shutdown request, the guest sends ports.
func control(c *vconn) {
	done := make(chan struct{})
	var lock sync.Mutex
	write := func(line string) error {
		lock.Lock()
		defer lock.Unlock()
		_, err := fmt.Fprintln(c, line)
		return err
	}
	go func() {
		defer close(done)
		lines := bufio.NewScanner(c)
		for lines.Scan() {
			f := strings.Fields(lines.Text())
			if len(f) == 1 && f[0] == "SHUTDOWN" {
				os.Exit(0) // The init script stops Docker and unmounts.
			}
			if len(f) == 2 && f[0] == "TIME" {
				setClock(f[1])
			}
		}
	}()
	defer c.Close()
	for {
		select {
		case <-done:
			return
		default:
		}
		// Subscribe before listing so no change is missed.
		resp, err := docker.Get(`http://docker/events?filters={"type":["container"],"event":["start","die"]}`)
		if err != nil {
			time.Sleep(20 * time.Millisecond)
			continue
		}
		events := json.NewDecoder(resp.Body)
		for {
			text, err := ports()
			if err == nil {
				err = write(text)
			}
			var event json.RawMessage
			if err != nil || events.Decode(&event) != nil {
				break
			}
		}
		resp.Body.Close()
	}
}

// Apple's NAT resolver drops some UDP queries, which costs a one or two second
// timeout. Accept UDP from containers and ask upstream over TCP.
func dns(upstream string) {
	conn, err := net.ListenPacket("udp", dnsAddress)
	if err != nil {
		log.Fatal(err)
	}
	go func() {
		l, err := net.Listen("tcp", dnsAddress)
		if err != nil {
			log.Fatal(err)
		}
		for {
			c, err := l.Accept()
			if err != nil {
				continue
			}
			go func() {
				u, err := net.DialTimeout("tcp", upstream, 3*time.Second)
				if err != nil {
					c.Close()
					return
				}
				splice(c.(stream), u.(stream))
			}()
		}
	}()
	for {
		buf := make([]byte, 4096)
		n, from, err := conn.ReadFrom(buf)
		if err != nil {
			continue
		}
		go func() {
			if reply := ask(upstream, buf[:n]); reply != nil {
				conn.WriteTo(reply, from)
			}
		}()
	}
}

func ask(upstream string, query []byte) []byte {
	if len(query) < 12 {
		return nil
	}
	for _, network := range []string{"tcp", "udp"} {
		c, err := net.DialTimeout(network, upstream, 2*time.Second)
		if err != nil {
			continue
		}
		c.SetDeadline(time.Now().Add(4 * time.Second))
		reply := make([]byte, 65535)
		if network == "udp" {
			c.Write(query)
			n, err := c.Read(reply)
			c.Close()
			if err == nil {
				return reply[:n]
			}
			continue
		}
		c.Write(append(binary.BigEndian.AppendUint16(nil, uint16(len(query))), query...))
		var size uint16
		err = binary.Read(c, binary.BigEndian, &size)
		if err == nil {
			_, err = io.ReadFull(c, reply[:size])
		}
		c.Close()
		if err != nil || size < 12 {
			continue
		}
		if limit := udpLimit(query); int(size) > limit {
			// Tell the client to retry over TCP: header plus question, TC bit set.
			short := append([]byte(nil), query...)
			short[2] = reply[2] | 2
			short[3] = reply[3]
			for i := 6; i < 12; i++ {
				short[i] = 0
			}
			return short[:questionEnd(short)]
		}
		return reply[:size]
	}
	return nil
}

func questionEnd(q []byte) int {
	i := 12
	for i < len(q) && q[i] != 0 {
		i += int(q[i]) + 1
	}
	return min(i+5, len(q))
}

// EDNS clients advertise a larger datagram in the OPT record after the question.
func udpLimit(q []byte) int {
	i := questionEnd(q)
	if binary.BigEndian.Uint16(q[10:]) > 0 && i+5 <= len(q) && q[i] == 0 && binary.BigEndian.Uint16(q[i+1:]) == 41 {
		return max(512, int(binary.BigEndian.Uint16(q[i+3:])))
	}
	return 512
}

func main() {
	log.SetFlags(0)
	if len(os.Args) == 3 && os.Args[1] == "dns" {
		dns(net.JoinHostPort(os.Args[2], "53"))
	}
	if len(os.Args) == 3 && os.Args[1] == "plain" {
		if !plain(os.Args[2]) {
			os.Exit(1)
		}
		return
	}
	if len(os.Args) > 2 && os.Args[1] == "builder" {
		serveBuilds(os.Args[2:])
	}
	go dns(net.JoinHostPort(os.Args[1], "53"))
	go serveVsock(portDocker, func(c *vconn) {
		forwardWhenReady(dockerSocket, c)
	})
	go serveVsock(portForward, func(c *vconn) {
		if port, err := strconv.ParseUint(readLine(c), 10, 16); err == nil {
			dialPort(port, c)
		} else {
			c.Close()
		}
	})
	serveVsock(portControl, control)
}
