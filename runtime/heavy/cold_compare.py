"""Compare Dockerfile builds with an empty BuildKit store per trial."""
import argparse
import json
import os
from pathlib import Path
import statistics
import subprocess
import tempfile
import time
import uuid

root = Path(__file__).resolve().parents[2]
parser = argparse.ArgumentParser()
parser.add_argument("context", type=Path)
parser.add_argument("--pairs", type=int, default=3)
parser.add_argument("--only", choices=("bloodstack","orb"), help="Run just one engine for a follow-up")
parser.add_argument("--prefetch-control", action="store_true",
                    help="Add a third arm with prefetch disabled, rotating the lead engine")
parser.add_argument("--match-gzip", action="store_true",
                    help="Use BS_GZIP_LEVEL on OrbStack too for a matched exporter comparison")
parser.add_argument("--check-script", type=Path, help="Local executable accepting an image tag")
parser.add_argument("--verify", nargs=argparse.REMAINDER, help="Run this command inside each image")
args = parser.parse_args()
if args.pairs < 1 or not (args.context / "Dockerfile").is_file():
    parser.error("Expected a Dockerfile context and at least one pair")
export_options = ""
if args.match_gzip:
    level = os.getenv("BS_GZIP_LEVEL", "")
    if level not in tuple("123456789"):
        parser.error("--match-gzip needs BS_GZIP_LEVEL=1 through 9")
    export_options = ",compression=gzip,compression-level=" + level
docker = ["docker", "--context", "orbstack"]
endpoint = subprocess.check_output(docker + ["context", "inspect", "orbstack", "--format", "{{.Endpoints.docker.Host}}"], text=True).strip()
if endpoint != f"unix://{Path.home()}/.orbstack/run/docker.sock":
    raise SystemExit("Expected local OrbStack")
image = "moby/buildkit@sha256:806a47f64ca083ba5729962932a9a5221cce2caf09948e20e671161835091f0c"
env = dict(os.environ, BS_COLD="1", PATH=str(root / "runtime") + os.pathsep + os.environ["PATH"])
trials = {"bloodstack": [], "orb": []}


if args.only:
    if args.prefetch_control:
        parser.error("--only cannot run a three-way experiment")
    trials = {args.only: []}
if args.prefetch_control:
    if env.get("BS_PREFETCH") != "1":
        parser.error("Use BS_PREFETCH=1 with --prefetch-control")
    trials["no_prefetch"] = []


def run(cmd, options=env):
    subprocess.run(cmd, check=True, env=options, stdout=os.sys.stderr)


def trial(engine, folder):
    name = "bs-" + uuid.uuid4().hex[:12]
    tag = name + ":trial"
    archive = folder / "image.tar"
    start = time.monotonic()
    if engine != "orb":
        run([root / "bloodstack", "vm", "build", args.context, "--output", archive, "--tag", tag],
            dict(env, BS_PREFETCH="0") if engine == "no_prefetch" else env)
        elapsed = time.monotonic() - start
    else:
        run(docker + ["buildx", "create", "--name", name, "--driver", "docker-container",
                      "--driver-opt", "image=" + image])
        try:
            run(docker + ["buildx", "build", "--builder", name, "--progress=plain", "--no-cache",
                          "-t", tag, "--output", f"type=docker,dest={archive}{export_options}", args.context])
            elapsed = time.monotonic() - start
        finally:
            run(docker + ["buildx", "rm", name])
    print(engine, "archive_bytes", archive.stat().st_size, file=os.sys.stderr, flush=True)
    run(docker + ["load", "-i", archive])
    try:
        run(docker + ["image", "inspect", "--format", "{{.Architecture}} {{.Id}}", tag])
        if args.check_script:
            run([args.check_script.resolve(), tag])
        if args.verify:
            run(docker + ["run", "--rm", "--network", "none", "--entrypoint", args.verify[0], tag, *args.verify[1:]])
    finally:
        run(docker + ["image", "rm", tag])
    return round(elapsed, 3)


for index in range(args.pairs):
    order = list(trials)
    if args.prefetch_control:
        offset = index % len(order)
        order = order[offset:] + order[:offset]
        if index // len(order) % 2:
            order.reverse()
    elif index % 2:
        order.reverse()
    for engine in order:
        with tempfile.TemporaryDirectory() as tmp:
            trials[engine].append(trial(engine, Path(tmp)))
        print(engine, trials[engine][-1], file=os.sys.stderr, flush=True)
print(json.dumps({"seconds": trials, "median": {k: statistics.median(v) for k, v in trials.items()}}, indent=2))
