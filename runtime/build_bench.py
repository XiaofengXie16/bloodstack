"""Compare clean production builds of xiaofeng-blog on two running engines."""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import random
import shutil
import statistics
import subprocess
import sys
import tempfile
import time

root = Path(__file__).resolve().parent
cli = [str(root.parent / "bloodstack"), "vm"]
docker = ["docker", "--context", "orbstack"]
image = "oven/bun:1.5.0-slim"
cpus = str(int(os.getenv("BS_CPUS", "1")))
memory = str(int(os.getenv("BS_MEMORY_MIB", "1024")))
deps = "snapshot" if os.getenv("BS_SNAPSHOT_DEPS") == "1" else "live"
stage = os.getenv("BS_STAGE") == "1"
matched = os.getenv("BS_MATCH_STORAGE") == "1"
if matched and not stage:
    raise SystemExit("Set BS_STAGE=1 for matched storage")
staging = (root / "stage-bun.sh").read_text()
source = Path(sys.argv[1]).resolve(strict=True)
os.environ["PATH"] = str(root) + os.pathsep + os.environ["PATH"]
endpoint = subprocess.check_output(docker + ["context", "inspect", "orbstack",
    "--format", "{{.Endpoints.docker.Host}}"], text=True).strip()
if endpoint != "unix://" + str(Path.home() / ".orbstack/run/docker.sock"):
    raise SystemExit("Expected local OrbStack")


def digest(folder):
    h = hashlib.sha256()
    for file in sorted(folder.rglob("*")):
        if file.is_file():
            h.update(str(file.relative_to(folder)).encode() + b"\0")
            h.update(hashlib.sha256(file.read_bytes()).digest())
    return h.hexdigest()


with tempfile.TemporaryDirectory(dir="/tmp") as tmp, ExitStack() as cleanup:
    project = Path(tmp).resolve() / "app"
    project.mkdir()
    for name in ("src", "public", "scripts", "package.json", "bun.lock", "tsconfig.json",
                 "bunfig.toml", "env.d.ts"):
        item = source / name
        (shutil.copytree if item.is_dir() else shutil.copyfile)(item, project / name)
    report = {"stage": stage, "bloodstack_dependencies": deps, "source_sha256": digest(project), "image": image, "cpus": int(cpus), "memory_mib": int(memory), "pairs": []}
    mount = ["-v", f"{project}:/project", "-w", "/project"]
    subprocess.run(docker + ["run", "--rm", *mount, image, "bun", "install",
                   "--ignore-scripts", "--frozen-lockfile"], stdout=subprocess.DEVNULL, check=True)
    engines = {"bloodstack": cli + ["run"],
               "orb": docker + ["run", "--rm", "--network", "none", "--cpus", cpus,
                                "--memory", memory + "m", *mount, image]}
    report["matched_storage"] = matched
    if matched:
        start = time.monotonic()
        volume = subprocess.check_output(docker + ["volume", "create"], text=True).strip()
        cleanup.callback(subprocess.run, docker + ["volume", "rm", volume], check=True)
        subprocess.run(docker + ["run", "--rm", "--network", "none", "-v", f"{volume}:/deps",
                       "-v", f"{project}/node_modules:/source:ro", "alpine:3.22",
                       "cp", "-a", "/source/.", "/deps/"], check=True)
        report["orb_volume_setup_s"] = round(time.monotonic() - start, 3)
        engines["orb"] = docker + ["run", "--rm", "--network", "none", "--cpus", cpus,
            "--memory", memory + "m", "-v", f"{project}:/host", "--tmpfs", "/project:size=384m,exec",
            "-v", f"{volume}:/project/node_modules:ro", "-w", "/project", image]
    os.environ["BS_SOCKET"] = tmp + "/engine.sock"
    start = time.monotonic()
    server = subprocess.Popen(cli + ["serve", "--image", image, "--project-rw", str(project)],
                              stdout=subprocess.PIPE)
    try:
        if server.stdout.readline() != b"READY\n":
            raise RuntimeError("Service failed")
        report["ready_s"] = round(time.monotonic() - start, 3)
        rng = random.Random(821)
        for i in range(12 if matched else 6):
            order = list(engines)
            rng.shuffle(order)
            pair = {}
            for name in order:
                cmd = engines[name]
                staged = stage and (matched or name == "bloodstack")
                # Each export gets a fresh name across both macOS file-sharing implementations.
                dest = f".result-{i}-{name}" if staged else ".output"
                out = project / dest
                if out.exists():
                    shutil.rmtree(out)
                action = ["sh", "-ec", staging, "stage", dest] if staged else ["bun", "run", "build"]
                start = time.monotonic()
                build = subprocess.run(cmd + action, capture_output=True, timeout=90)
                pair[name] = round(time.monotonic() - start, 3)
                if build.returncode:
                    raise RuntimeError((name, i, build.returncode, build.stderr.decode(errors="replace")[-1800:]))
                binary = f"/host/{dest}/blog" if staged else ".output/blog"
                verify = subprocess.check_output(cmd + [binary, "--verify"], timeout=30)
                if b"Verified" not in verify:
                    raise RuntimeError(verify)
                for key in ("public", "compressed"):
                    sha = digest(out / key)
                    if sha != report.setdefault(key, sha):
                        raise RuntimeError(f"{key} output differs at {name} round {i}")
                if staged:
                    shutil.rmtree(out)
                print(i, name, pair[name], verify.decode().strip(), flush=True)
            if i:
                report["pairs"].append(pair)
        report["median_s"] = {name: statistics.median(p[name] for p in report["pairs"])
                              for name in engines}
        print(report["median_s"])
        suffix = "matched" if matched else str(int(stage))
        (root / "build" / f"blog-{cpus}-{memory}-{deps}-{suffix}.json").write_text(json.dumps(report, indent=2) + "\n")
    finally:
        if server.poll() is None:
            try:
                subprocess.run(cli + ["stop"], check=True, timeout=8)
                server.wait(timeout=5)
            finally:
                server.kill()
                server.wait()
