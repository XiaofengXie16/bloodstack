"""Check published ports of a running engine with difficult connections.

Usage: python3 runtime/engine/test_ports.py [--restart]. Creates and removes only bs-ports-* containers.
--restart also lets the VM sleep and restarts the engine. Use it only on an engine without other containers.
"""
import concurrent.futures
import hashlib
import os
from pathlib import Path
import socket
import struct
import subprocess
import sys
import threading
import time

here = Path(__file__).resolve().parent
home = Path(os.getenv("BS_HOME", Path.home() / ".bloodstack"))
image = os.getenv("TEST_PYTHON_IMAGE", "python:3.13-alpine")
MB = 1 << 20

# Runs in the container and in this process. A connection starts with one line: command and size.
SHARED = r'''
import hashlib, os, socket, socketserver, struct, sys, threading, time

def data(size, seed=b""):
    """The same bytes on both sides, without a repeating pattern that could hide a lost or doubled part."""
    block = hashlib.shake_256(seed + b"bs").digest(1 << 20)
    for n in range(0, size, 1 << 20):
        yield (n.to_bytes(8, "big") + block)[:min(size - n, 1 << 20)]

def digest(parts):
    h = hashlib.sha256()
    for part in parts: h.update(part)
    return h.hexdigest()

def rest(c):
    while part := c.recv(1 << 18): yield part

def reset(c):
    c.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    c.close()
'''
SERVER = SHARED + r'''
class Handler(socketserver.BaseRequestHandler):
    def handle(self):
        c, line = self.request, b""
        c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        while not line.endswith(b"\n"):
            byte = c.recv(1)
            if not byte: return
            line += byte
        command, size = line.split(); size = int(size)
        if command == b"NAME": c.sendall(sys.argv[1].encode())
        if command == b"DOWN":
            for part in data(size): c.sendall(part)
        if command == b"UP": c.sendall(digest(rest(c)).encode())
        if command == b"ECHO":
            for part in rest(c): c.sendall(part)
        if command == b"FIRST":  # End our side, and keep reading.
            c.sendall(b"mine"); c.shutdown(socket.SHUT_WR)
            open("/tmp/first", "w").write(digest(rest(c)))
        if command == b"LAST": c.sendall(open("/tmp/first").read().encode())
        if command == b"PAUSE":  # Read nothing for a while.
            time.sleep(2); c.sendall(digest(rest(c)).encode())
        if command == b"RESET": c.sendall(bytes(size)); reset(c)
        if command == b"TICK":
            start = time.monotonic()
            for n in range(30):
                time.sleep(max(0, start + n * 0.1 - time.monotonic()))
                c.sendall(b"." * size)

class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address, daemon_threads, request_queue_size = True, True, 1024
    def handle_error(self, request, address): pass

Server(("", 80), Handler).serve_forever()
'''
exec(SHARED)
failed = []


def check(name, ok, detail=""):
    print("PASS" if ok else "FAIL", name, detail, flush=True)
    if not ok:
        failed.append(name)


def docker(*command, ok=True):
    env = {k: v for k, v in os.environ.items() if k != "DOCKER_CONTEXT"} | {"DOCKER_HOST": f"unix://{home}/docker.sock"}
    result = subprocess.run(["docker", *command], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if ok and result.returncode:
        raise SystemExit(f"docker {command[0]}: {result.stdout}")
    return result.stdout.strip()


def dial(port, command, size=0):
    c = socket.create_connection(("127.0.0.1", port), timeout=30)
    c.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
    c.sendall(f"{command} {size}\n".encode())
    return c


def ask(port, command, size=0):
    with dial(port, command, size) as c:
        return b"".join(rest(c))


def serve(name, port=0):
    """Start a server and return its port once it answers."""
    docker("run", "-d", "--name", name, "-p", f"127.0.0.1:{port or ''}:80", image, "python3", "-c", SERVER, name)
    port = int(docker("port", name, "80").split(":")[-1])
    for _ in range(100):
        try:
            if ask(port, "NAME") == name.encode():
                return port
        except OSError:
            pass
        time.sleep(0.1)
    raise SystemExit(f"{name} does not answer")


def upload(port, command, size):
    with dial(port, command, size) as c:
        for part in data(size):
            c.sendall(part)
        c.shutdown(socket.SHUT_WR)
        return b"".join(rest(c)).decode()


def echo(port, size, seed):
    def send():
        for part in data(size, seed):
            c.sendall(part)
        c.shutdown(socket.SHUT_WR)
    with dial(port, "ECHO") as c:
        sender = threading.Thread(target=send)
        sender.start()
        got = digest(rest(c))
        sender.join()
    return got == digest(data(size, seed))


def descriptors():
    pid = (home / "engine.pid").read_text().strip()
    return subprocess.run(["lsof", "-p", pid], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True).stdout.count("\n")


def streams(port):
    for size in (5, 9000, 300000):
        with dial(port, "TICK", size) as c:
            arrived = []
            for _ in range(30):
                left = size
                while left:
                    left -= len(c.recv(min(left, 1 << 18))) or sys.exit("stream ended early")
                arrived.append(time.monotonic())
        # The earliest arrival defines the schedule, so every delay is counted against the best case.
        base = min(t - n * 0.1 for n, t in enumerate(arrived))
        worst = max(t - n * 0.1 - base for n, t in enumerate(arrived)) * 1000
        check(f"a stream of {size} bytes every 100 ms is not held back", worst < 50, f"worst delay {worst:.1f} ms")
    with dial(port, "ECHO") as c:
        trips = []
        for _ in range(30):
            time.sleep(0.1)
            start = time.monotonic()
            c.sendall(b"key")
            got = b""
            while len(got) < 3:
                got += c.recv(3) or sys.exit("echo ended early")
            trips.append((time.monotonic() - start) * 1000)
    check("a few typed bytes come straight back", max(trips) < 50, f"median {sorted(trips)[15]:.2f} ms, worst {max(trips):.2f} ms")


def transfers(port):
    size = 512 * MB
    want = digest(data(size))
    with dial(port, "DOWN", size) as c:
        check("512 MB download arrives intact", digest(rest(c)) == want)
    check("512 MB upload arrives intact, and the answer follows our half-close", upload(port, "UP", size) == want)
    check("128 MB in both directions at once", echo(port, 128 * MB, b""))
    for size in (0, 1, 8191, 131071, 131072, 131073, 262144, 262145):
        with dial(port, "DOWN", size) as c:
            down = digest(rest(c))
        if not down == upload(port, "UP", size) == digest(data(size)):
            check(f"{size} bytes", False)
    check("sizes around the buffer limits", not any("bytes" in name for name in failed))
    with dial(port, "FIRST") as c:
        check("the server ends its side first", b"".join(iter(lambda: c.recv(100), b"")) == b"mine")
        for part in data(32 * MB):
            c.sendall(part)
    time.sleep(1)
    check("and still receives everything", ask(port, "LAST").decode() == digest(data(32 * MB)))


def stalls(port):
    size = 64 * MB
    with dial(port, "DOWN", size) as c:
        time.sleep(2)
        start = time.monotonic()
        other = ask(port, "NAME")
        check("a client that does not read holds up nobody else", other and time.monotonic() - start < 1)
        check("and gets everything later", digest(rest(c)) == digest(data(size)))
    check("a server that does not read gets everything later", upload(port, "PAUSE", size) == digest(data(size)))


def resets(port):
    before = descriptors()
    for n in range(40):
        c = dial(port, "DOWN" if n % 2 else "UP", 64 * MB)
        if n % 2:
            c.recv(1 + n * 5000)
        else:
            c.sendall(bytes(1 + n * 5000))
        reset(c)
    for _ in range(10):
        try:
            ask(port, "RESET", 100000)
        except ConnectionError:
            pass
    check("resets from both sides do not disturb the next client", ask(port, "NAME") != b"")
    for _ in range(50):
        after = descriptors()
        if after <= before + 8:  # Ready connections may have been counted at a different moment.
            break
        time.sleep(0.2)
    check("and leave no descriptors behind", after <= before + 8, f"{before} before, {after} after")


def parallel(port):
    before, together = descriptors(), threading.Barrier(500)

    def one(n):
        with dial(port, "ECHO") as c:
            together.wait(60)  # All connections are open now.
            want = digest(data(100000, str(n).encode()))
            for part in data(100000, str(n).encode()):
                c.sendall(part)
            c.shutdown(socket.SHUT_WR)
            return digest(rest(c)) == want
    with concurrent.futures.ThreadPoolExecutor(500) as pool:
        good = sum(pool.map(one, range(500)))
    check("500 connections at once, each with its own data", good == 500, f"{good} correct")
    time.sleep(2)
    after = descriptors()
    check("and leave no descriptors behind", after <= before + 8, f"{before} before, {after} after")


def removal(port):
    with dial(port, "DOWN", 1 << 40) as c:
        c.recv(MB)
        threading.Thread(target=docker, args=("rm", "-f", "bs-ports-a")).start()
        start = time.monotonic()
        try:
            for _ in rest(c):
                pass
        except ConnectionError:
            pass
        check("a transfer ends when its container is removed", time.monotonic() - start < 15)
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=1).close()
            time.sleep(0.1)
        except ConnectionRefusedError:
            break
    else:
        check("the port closes", False)
    serve("bs-ports-b", port)
    names = {ask(port, "NAME") for _ in range(50)}
    check("the next container on the same port gets all its clients", names == {b"bs-ports-b"}, str(names))
    docker("rm", "-f", "bs-ports-b")


def engine(command, **env):
    subprocess.run(["sh", here.parent / "bloodstack-vm", command], env={**os.environ, **env}, stdout=subprocess.DEVNULL, check=True)


def restarts():
    engine("down")
    engine("up", BS_IDLE_SECONDS="3")
    for turn in ("first", "second"):
        port = serve("bs-ports-a")
        ask(port, "NAME")
        docker("rm", "-f", "bs-ports-a")
        start = time.monotonic()
        while (home / "state").read_text() != "asleep" and time.monotonic() - start < 30:
            time.sleep(0.1)
        check(f"the VM falls asleep after the {turn} published port", time.monotonic() - start < 30, f"{time.monotonic() - start:.1f} s")
    port = serve("bs-ports-a")
    check("ports work after waking up", all(ask(port, "NAME") == b"bs-ports-a" for _ in range(50)) and echo(port, 32 * MB, b""))
    engine("down")
    engine("up")
    docker("start", "bs-ports-a")
    port = int(docker("port", "bs-ports-a", "80").split(":")[-1])
    for _ in range(50):
        try:
            if ask(port, "NAME"):
                break
        except OSError:
            time.sleep(0.1)
    check("ports work after an engine restart", all(ask(port, "NAME") == b"bs-ports-a" for _ in range(50)) and echo(port, 32 * MB, b""))


try:
    docker("rm", "-f", "bs-ports-a", "bs-ports-b", ok=False)
    port = serve("bs-ports-a")
    for test in (streams, transfers, stalls, resets, parallel, removal):
        test(port)
    if "--restart" in sys.argv[1:]:
        restarts()
finally:
    docker("rm", "-f", "bs-ports-a", "bs-ports-b", ok=False)
print("FAILED: " + ", ".join(failed) if failed else "PASS all port checks")
sys.exit(bool(failed))
