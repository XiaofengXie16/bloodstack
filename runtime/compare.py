"""Run sequential randomized trials, each with a fresh guest or container."""
import json
import os
import random
import statistics
import subprocess
import time
import sys
from pathlib import Path

root = Path(__file__).resolve().parent
kernel = Path(os.getenv("BS_KERNEL", Path.home() /
              "Library/Application Support/com.apple.container/kernels/default.kernel-arm64"))
image = "alpine:3.22"
docker = ["docker", "--context", "orbstack"]
engines = {
    "orb": docker + ["run", "--rm", "--network", "none", "--cpus", "1", "--memory", "512m", image],
    "orb_tmpfs": docker + ["run", "--rm", "--network", "none", "--cpus", "1", "--memory", "512m", "--tmpfs", "/tmp:size=128m", image],
    "vm": [str(root / "build/boot"), str(kernel), str(root / "build/root.cpio")],
}
service = sys.argv[1:] == ["--service"]
if service:
    engines["service"] = [str(root.parent / "bloodstack"), "vm", "run"]
    del engines["vm"]
work = (root / "work").read_text()
cases = {
    "startup": (["true"], b"", 0),
    "compress": (["sh", "-c", work, "work", "compress"], None, 0),
    "files": (["sh", "-c", work, "work", "files"], None, 0),
}
rng = random.Random(821)
report = {"kernel": kernel.resolve().name, "samples_ms": {}, "medians_ms": {}}
endpoint = subprocess.check_output(docker + ["context", "inspect", "orbstack", "--format",
                                            "{{.Endpoints.docker.Host}}"], text=True).strip()
if endpoint != "unix://" + str(Path.home() / ".orbstack/run/docker.sock"):
    raise SystemExit("Expected local OrbStack")
for name, engine in engines.items():
    for args, expected, status in [
        (["sh", "-c", "exit 19"], b"", 19),
        (["printf", "%s|%s", "a'b", "$(false)"], b"a'b|$(false)", 0),
        (["sha256sum", "/bin/busybox"], None, 0),
    ]:
        result = subprocess.run(engine + args, capture_output=True, timeout=30)
        if expected is None:
            digest = result.stdout.split()[0].decode()
            expected = result.stdout
            if report.setdefault("busybox", digest) != digest:
                raise SystemExit("Different guest binaries")
        if result.returncode != status or result.stdout != expected:
            raise SystemExit((name, args, result))
for case, (args, expected, status) in cases.items():
    samples = {name: [] for name in engines if case == "files" or name != "orb_tmpfs"}
    for i in range(22 if service else 12):
        order = list(samples)
        rng.shuffle(order)
        for name in order:
            start = time.monotonic_ns()
            result = subprocess.run(engines[name] + args, capture_output=True, timeout=30)
            elapsed = (time.monotonic_ns() - start) / 1e6
            if expected is None:
                expected = result.stdout
                if not expected.strip():
                    raise SystemExit("Missing workload result")
            if result.returncode != status or result.stdout != expected:
                raise SystemExit((case, name, expected, result))
            if i:
                samples[name].append(round(elapsed, 3))
    report["samples_ms"][case] = samples
    report["medians_ms"][case] = {k: statistics.median(v) for k, v in samples.items()}
    print(case, report["medians_ms"][case], flush=True)
(root / "build" / ("service.json" if service else "results.json")).write_text(json.dumps(report, indent=2) + "\n")
