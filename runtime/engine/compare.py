"""Compare the BloodStack engine with OrbStack through the same Docker client.

Offline apart from the image pull. Engines alternate order each round and never run at once.
"""
import argparse, json, os, random, shutil, statistics, subprocess, sys, tempfile, time, uuid
from pathlib import Path

cli = argparse.ArgumentParser(description=__doc__)
cli.add_argument("--rounds", type=int, default=5)
cli.add_argument("--only", nargs="*", help="Case names")
cli.add_argument("--image", default="alpine:3.22")
args = cli.parse_args()
socks = {"bloodstack": Path(os.getenv("BS_HOME", Path.home() / ".bloodstack")) / "docker.sock",
         "orb": Path.home() / ".orbstack/run/docker.sock"}
tag = "bs-cmp-" + uuid.uuid4().hex[:8]
work = Path(tempfile.mkdtemp(prefix=".bs-cmp.", dir=Path.home()))


def docker(engine, *cmd, **kw):
    env = {k: v for k, v in os.environ.items() if k != "DOCKER_CONTEXT"}
    env["DOCKER_HOST"] = f"unix://{socks[engine]}"
    return subprocess.run(["docker", *cmd], env=env, check=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE, **kw).stdout


def guest(engine, script, *options):
    """Time work inside the guest so client startup does not dilute it."""
    out = docker(engine, "exec", *options, f"{tag}", "sh", "-c",
                 f"a=$(cut -d' ' -f1 /proc/uptime); ({script}) >/dev/null 2>&1 || exit 1; b=$(cut -d' ' -f1 /proc/uptime); awk \"BEGIN{{print $b-$a}}\"")
    return float(out)


def wall(f):
    t = time.monotonic(); f(); return time.monotonic() - t


def build(engine, edit):
    context = work / "ctx"
    if edit:
        (context / "app.txt").write_text(uuid.uuid4().hex)
    return wall(lambda: docker(engine, "build", "-q", "-t", tag + "-img", str(context)))


def port(engine):
    number = docker(engine, "port", tag, "80").decode().split(":")[-1].strip()
    def fetch():
        subprocess.run(["curl", "-fsS", "--max-time", "20", "-o", "/dev/null", "--retry", "3", "--retry-connrefused", f"http://127.0.0.1:{number}/big"], check=True)
    return wall(fetch)


cases = {
    "container start and exit": lambda e: wall(lambda: docker(e, "run", "--rm", args.image, "true")),
    "exec": lambda e: wall(lambda: docker(e, "exec", tag, "true")),
    "cached build": lambda e: build(e, False),
    "rebuild after edit": lambda e: build(e, True),
    "bind mount: write 3000 files": lambda e: guest(e, "rm -rf /m/f; mkdir /m/f; i=0; while [ $i -lt 3000 ]; do echo $i >/m/f/$i; i=$((i+1)); done"),
    "bind mount: read 3000 files": lambda e: guest(e, "cat /m/f/* | wc -c"),
    "bind mount: list and stat": lambda e: guest(e, "for i in 1 2 3 4 5; do find /m/f -type f -size +9k; done"),
    "bind mount: read 512 MB": lambda e: guest(e, "dd if=/m/big of=/dev/null bs=1M"),
    "volume: write 1 GB and sync": lambda e: guest(e, "dd if=/dev/zero of=/v/big bs=1M count=1024 conv=fsync"),
    "volume: 300 fsyncs": lambda e: guest(e, "i=0; while [ $i -lt 300 ]; do dd if=/dev/zero of=/v/s bs=4k count=1 conv=fsync 2>/dev/null; i=$((i+1)); done"),
    "container layer: 20000 files": lambda e: guest(e, "mkdir /t; i=0; while [ $i -lt 20000 ]; do : >/t/$i; i=$((i+1)); done; rm -rf /t"),
    "download 512 MB from port": port,
}
names = args.only or list(cases)
samples = {n: {e: [] for e in socks} for n in names}
try:
    (work / "ctx").mkdir()
    (work / "ctx/Dockerfile").write_text(f"FROM {args.image}\nRUN echo deps >/deps\nCOPY . /app\nRUN cat /app/app.txt >/out\n")
    (work / "ctx/app.txt").write_text("one")
    for e in socks:
        docker(e, "pull", "-q", args.image)
        mount = work / e
        mount.mkdir()
        with (mount / "big").open("wb") as f:
            block = os.urandom(1 << 20)
            for _ in range(512):
                f.write(block)
        (mount / "serve.sh").write_text("while true; do { printf 'HTTP/1.0 200 OK\\r\\n\\r\\n'; cat /tmp/big; } | nc -l -p 80; done\n")
        docker(e, "run", "-d", "--name", tag, "-p", f"127.0.0.1:{18080 + list(socks).index(e)}:80", "-v", f"{mount}:/m", "-v", f"{tag}:/v", args.image,
               "sh", "-c", "cp /m/big /tmp/big; exec sh /m/serve.sh")
        build(e, True)
    time.sleep(2)
    for index in range(args.rounds):
        for name in names:
            order = list(socks)
            if index % 2:
                order.reverse()
            for e in order:
                samples[name][e].append(round(cases[name](e), 4))
finally:
    for e in socks:
        for cmd in (("rm", "-f", tag), ("volume", "rm", tag), ("image", "rm", tag + "-img")):
            try: docker(e, *cmd)
            except subprocess.CalledProcessError: pass
    shutil.rmtree(work, ignore_errors=True)
print(f"{'case':34}{'BloodStack':>11}{'OrbStack':>10}  wins", file=sys.stderr)
for n in names:
    b, o = samples[n]["bloodstack"], samples[n]["orb"]
    print(f"{n:34}{statistics.median(b)*1000:9.0f}ms{statistics.median(o)*1000:8.0f}ms  {sum(x < y for x, y in zip(b, o))}/{len(b)}", file=sys.stderr)
print(json.dumps(samples))
