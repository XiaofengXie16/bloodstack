"""Check that a build step survives a slow name server, on the C library of Alpine.

Usage: python3 runtime/heavy/test_dns.py. It needs Go but no registry access.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile

root = Path(__file__).resolve().parents[2]

# Answers every address lookup with 127.0.0.1 after a delay. The first argument is the delay.
SERVER = '''package main

import ("net"; "os"; "time")

func main() {
	delay, _ := time.ParseDuration(os.Args[1])
	conn, err := net.ListenPacket("udp", "127.0.0.1:53")
	if err != nil { panic(err) }
	for {
		buf := make([]byte, 512)
		n, from, err := conn.ReadFrom(buf)
		if err != nil { continue }
		go func() {
			time.Sleep(delay)
			end := 12
			for buf[end] != 0 { end += int(buf[end]) + 1 }
			end += 5
			reply := append([]byte{}, buf[:min(end, n)]...)
			reply[2], reply[3] = 0x81, 0x80
			for i := 6; i < 12; i++ { reply[i] = 0 }
			if buf[end-3] == 1 {
				reply[7] = 1
				reply = append(reply, 0xc0, 12, 0, 1, 0, 1, 0, 0, 0, 60, 0, 4, 127, 0, 0, 1)
			}
			conn.WriteTo(reply, from)
		}()
	}
}
'''

# The step keeps the options it was given and only swaps the name server.
# Nothing listens on port 1, so "refused" means that the name was found.
DOCKERFILE = '''FROM scratch
COPY root/ /
COPY server /server
RUN ["/bin/busybox", "--install", "-s", "/bin"]
ARG DELAY
RUN mkdir -p /r/etc && cp -a /bin /lib /r && grep ^options /etc/resolv.conf >/r/etc/resolv.conf \\
 && echo nameserver 127.0.0.1 >>/r/etc/resolv.conf && cat /r/etc/resolv.conf && { /server $DELAY & sleep 0.3; } \\
 && { chroot /r /bin/wget -T 20 -O /dev/null http://slow.test:1/ 2>&1 || true; } | tee /out && grep -q refused /out
'''


def main():
    failed = False
    with tempfile.TemporaryDirectory() as tmp:
        folder = Path(tmp)
        (folder / "root").mkdir()
        with open(root / "runtime/build/heavy/builder.cpio", "rb") as archive:
            subprocess.run(["cpio", "-idm", "bin/busybox", "lib/ld-musl-*"], stdin=archive, cwd=folder / "root",
                           stderr=subprocess.DEVNULL)
        (folder / "main.go").write_text(SERVER)
        subprocess.run(["go", "build", "-o", folder / "server", folder / "main.go"], check=True,
                       env=dict(os.environ, CGO_ENABLED="0", GOOS="linux", GOARCH="arm64"))
        (folder / "Dockerfile").write_text(DOCKERFILE)
        env = dict(os.environ, BS_CACHE_DIR=str(folder / "cache"), BS_BUILDER_IDLE_SECONDS="1")
        (folder / "cache").mkdir()
        project = folder / "project"
        project.mkdir()
        for name in ("root", "server", "Dockerfile"):
            (folder / name).rename(project / name)
        cases = [(delay, options) for options in (["--cold"], []) for delay in ("0s", "1500ms", "3s")]
        for number, (delay, options) in enumerate(cases):
            result = subprocess.run(["sh", root / "runtime/bloodstack-vm", "build", project, *options,
                                     "--build-arg", f"DELAY={delay}", "--output", folder / f"{number}.tar"],
                                    env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            print("PASS" if result.returncode == 0 else "FAIL", f"name server answers after {delay} {options}", flush=True)
            if result.returncode:
                failed = True
                print(result.stdout[-1500:])
    if failed:
        sys.exit(1)
    print("PASS dns")


if __name__ == "__main__":
    main()
