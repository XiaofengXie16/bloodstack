"""Measure host edits through a live read-only mount on each running engine."""
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import statistics
import subprocess
import tempfile
import time

root = Path(__file__).resolve().parent.parent
cli = [str(root / "bloodstack"), "vm"]
docker = ["docker", "--context", "orbstack"]
os.environ["PATH"] = str(root / "runtime") + os.pathsep + os.environ["PATH"]
endpoint = subprocess.check_output(docker + ["context", "inspect", "orbstack",
    "--format", "{{.Endpoints.docker.Host}}"], text=True).strip()
if endpoint != "unix://" + str(Path.home() / ".orbstack/run/docker.sock"):
    raise SystemExit("Expected local OrbStack")

with tempfile.TemporaryDirectory(dir="/tmp") as temp:
    project = Path(temp).resolve() / "sample project"
    project.mkdir()
    os.environ["BS_SOCKET"] = temp + "/vm.sock"
    for src in sorted((root / "scripts").glob("*.sh")):
        shutil.copyfile(src, project / src.name)
    target = project / "edit.sh"
    target.write_text("echo original\n")
    engines = {
        "bloodstack": cli + ["run"],
        "orbstack": docker + ["run", "--rm", "--network", "none", "--cpus", "1",
            "--memory", "512m", "-v", f"{project}:/project:ro", "-w", "/project", "alpine:3.22"],
    }
    script = '''set -eo pipefail
test "$PWD" = /project
for f in *.sh; do sh -n "$f"; done
sh edit.sh
cat *.sh | sha256sum
'''
    samples = {name: [] for name in engines}
    rng = random.Random(821)
    started = time.monotonic_ns()
    server = subprocess.Popen(cli + ["serve", "--project", str(project)], stdout=subprocess.PIPE)
    try:
        if server.stdout.readline() != b"READY\n":
            raise RuntimeError("Project mount failed")
        ready = (time.monotonic_ns() - started) / 1e6
        for command in engines.values():
            subprocess.run(command + ["sh", "-ec",
                'if touch forbidden 2>/dev/null; then exit 1; fi; test ! -e forbidden'],
                check=True, timeout=30)
            if (project / "forbidden").exists():
                raise RuntimeError("Host project was writable")
        for trial in range(22):
            order = list(engines)
            rng.shuffle(order)
            for name in order:
                token = f"{trial}-{name}"
                source = f"echo {token}\n"
                if trial % 2:
                    target.write_text(source)
                else:
                    swap = project / "swap"
                    swap.write_text(source)
                    swap.replace(target)
                digest = hashlib.sha256(b"".join(p.read_bytes() for p in sorted(project.glob("*.sh"))))
                expected = f"{token}\n{digest.hexdigest()}  -\n".encode()
                start = time.monotonic_ns()
                output = subprocess.check_output(engines[name] + ["sh", "-c", script], timeout=30)
                elapsed = (time.monotonic_ns() - start) / 1e6
                if output != expected:
                    raise RuntimeError((name, expected, output))
                if trial:
                    samples[name].append(round(elapsed, 3))
        report = dict(ready_ms=round(ready, 3), files=len(list(project.glob("*.sh"))),
                      samples_ms=samples, medians_ms={k: statistics.median(v) for k,v in samples.items()})
        print(report)
        (root / "runtime/build/project.json").write_text(json.dumps(report, indent=2) + "\n")
    finally:
        if server.poll() is None:
            try:
                subprocess.run(cli + ["stop"], timeout=8, check=True)
                if server.wait(timeout=5):
                    raise RuntimeError("Shutdown failed")
            finally:
                server.kill()
                server.wait()
