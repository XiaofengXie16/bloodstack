"""Check that containers always see the newest bytes after edits on the Mac, and vice versa."""
import collections, hashlib, os, subprocess, sys, tempfile
from pathlib import Path

env = dict(os.environ, DOCKER_HOST=f"unix://{Path(os.getenv('BS_HOME', Path.home() / '.bloodstack'))}/docker.sock")
env.pop("DOCKER_CONTEXT", None)
with tempfile.TemporaryDirectory(prefix=".bs-coherence.", dir=Path.home()) as tmp:
    f = Path(tmp) / "f"
    f.write_bytes(b"start")
    name = "bs-test-coherence"
    subprocess.run(["docker", "run", "-d", "--rm", "--name", name, "-v", f"{tmp}:/m", "alpine:3.22", "sleep", "600"], env=env, check=True, stdout=subprocess.DEVNULL)
    guest = subprocess.Popen(["docker", "exec", "-i", name, "sh"], env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    def ask(command):
        guest.stdin.write(command.encode() + b" 2>&1\n"); guest.stdin.flush()
        return guest.stdout.readline().decode().split()[0]
    def digest():
        return hashlib.sha1(f.read_bytes()).hexdigest()
    wrong = collections.Counter()
    try:
        size = 64 << 10
        for i in range(400):
            data = os.urandom(size)
            kind = i % 5
            if kind == 0:  # same size, in place
                with f.open("r+b") as h: h.write(data)
            elif kind == 1:  # atomic replace
                (Path(tmp) / "n").write_bytes(data); os.replace(Path(tmp) / "n", f)
            elif kind == 2:  # same size and restored mtime
                old = f.stat()
                with f.open("r+b") as h: h.write(data[:old.st_size])
                os.utime(f, ns=(old.st_atime_ns, old.st_mtime_ns))
            elif kind == 3:  # different size
                f.write_bytes(data[: 1 + i * 7])
            else:  # written by the container, read by the Mac
                got = ask(f"head -c {size} /dev/urandom >/m/f; sha1sum /m/f")
                if got != digest(): wrong["mac", kind] += 1
            got = ask("sha1sum /m/f")
            if got != digest(): wrong["missing" if "sha1sum" in got else "stale", kind] += 1
    finally:
        guest.kill()
        subprocess.run(["docker", "rm", "-f", name], env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
if wrong: sys.exit(f"FAIL {dict(wrong)}")
print("PASS 400 edits, no stale reads")
