"""Run an isolated local service, verify job boundaries and measure the CLI."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

root = Path(__file__).resolve().parent
cli = [str(root.parent / "bloodstack"), "vm"]
os.environ["PATH"] = str(root) + os.pathsep + os.environ["PATH"]


def check(args, out=b"", err=b"", status=0):
    p = subprocess.run(cli + ["run", *args], capture_output=True, timeout=25)
    if (p.returncode, p.stdout, p.stderr) != (status, out, err):
        raise RuntimeError(p)


with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
    os.environ["BS_SOCKET"] = tmp + "/engine.sock"
    starts = []
    for trial in range(5):
        t = time.monotonic_ns()
        server = subprocess.Popen(cli + ["serve"], stdout=subprocess.PIPE)
        try:
            if server.stdout.readline() != b"READY\n":
                raise RuntimeError("VM did not start")
            starts.append(round((time.monotonic_ns() - t) / 1e6, 3))
            check(["true"])
            if trial == 4:
                check(["sh", "-ec", 'test "$$" = 1; touch /tmp/probe /etc/probe; echo ok; echo err >&2; exit 19'],
                      b"ok\n", b"err\n", 19)
                check(["sh", "-ec", 'test "$$" = 1; test ! -e /tmp/probe; test ! -e /etc/probe'])
                check(["printf", "%s|%s|%s", "", "a'b", "$(false)"], b"|a'b|$(false)")
                check(["head", "-c", "8192", "/dev/zero"], bytes(8192))
                print("Ready times (ms)", starts, flush=True)
                subprocess.run([sys.executable, root / "compare.py", "--service"], check=True)
                path = root / "build/service.json"
                data = json.loads(path.read_text())
                data["ready_ms"] = starts
                path.write_text(json.dumps(data, indent=2) + "\n")
        finally:
            if server.poll() is None:
                try:
                    subprocess.run(cli + ["stop"], check=True, timeout=8)
                    if server.wait(timeout=5):
                        raise RuntimeError("VM shutdown failed")
                finally:
                    server.kill()
                    server.wait()
