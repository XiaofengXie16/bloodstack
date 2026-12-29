"""Run opt-in integration checks on a dedicated Mac. Only redacted status is recorded."""
import datetime
import json
import os
import platform
import plistlib
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCKER = ["docker", "--context", "orbstack"]
ENV = dict(os.environ)
for key in ("DOCKER_HOST", "DOCKER_CONTEXT", "DOCKER_TLS_VERIFY", "DOCKER_API_VERSION",
            "TEST_IMAGE", "COMPOSE_FILE", "COMPOSE_PROJECT_NAME", "COMPOSE_PROFILES"):
    ENV.pop(key, None)


def output(*cmd):
    return subprocess.check_output(cmd, text=True, cwd=ROOT, timeout=30, env=ENV,
                                   stderr=subprocess.DEVNULL).strip()


def verify_endpoint(host, expected):
    if not host.startswith("unix:///"):
        raise ValueError("OrbStack must use a local Unix socket")
    path = Path(host[7:])
    if not expected.is_socket() or not path.is_socket() or not path.samefile(expected):
        raise ValueError("OrbStack context must use the current user's OrbStack socket")
    return path


def preflight(report):
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise ValueError("Requires native Apple Silicon macOS")
    version = output("sw_vers", "-productVersion")
    if int(version.split(".")[0]) < 26 or output("sysctl", "-n", "kern.hv_support") != "1":
        raise ValueError("Requires macOS 26+ and hardware virtualization")
    if output("git", "status", "--porcelain"):
        raise ValueError("Use a clean checkout to identify the tested revision")
    with open("/Applications/OrbStack.app/Contents/Info.plist", "rb") as f:
        orb_version = plistlib.load(f)["CFBundleShortVersionString"]
    report["versions"] = {
        "revision": output("git", "rev-parse", "HEAD"),
        "macOS": version, "hardware": output("sysctl", "-n", "hw.model"),
        "blood": output("blood", "--version").splitlines()[0],
        "apple": output("container", "--version").splitlines()[0],
        "orbstack": orb_version,
        "compose": output(*DOCKER, "compose", "version", "--short"),
    }
    context = json.loads(output("docker", "context", "inspect", "orbstack"))[0]
    socket = verify_endpoint(context["Endpoints"]["docker"]["Host"],
                             Path.home() / ".orbstack/run/docker.sock")
    report["versions"]["docker"] = output(*DOCKER, "version", "--format",
                                           "{{.Client.Version}} / {{.Server.Version}}")
    output("container", "list")
    return socket


def exercise(step):
    context = output("docker", "context", "show")
    try:
        for engine in ("apple", "orb"):
            for attempt in (1, 2):
                step(f"{engine} lifecycle {attempt}", "scripts/live.sh", engine)
        step("OrbStack Compose", "scripts/compose-live.sh")
    finally:
        if output("docker", "context", "show") != context:
            raise ValueError("Default Docker context changed during the test")


def main():
    work = Path(tempfile.mkdtemp(prefix="bloodstack-review-"))
    report_path = work / "checks.json"
    print(f"Local result: {report_path}", flush=True)
    report = {"utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
              "status": "incomplete", "checks": [], "production_approved": False}
    current = "preflight"

    def save():
        temp = work / "checks.tmp"
        temp.write_text(json.dumps(report, indent=2) + "\n")
        temp.replace(report_path)

    def step(label, *cmd):
        nonlocal current
        current = label
        item = {"name": label, "status": "running"}
        report["checks"].append(item)
        save()
        print(label, flush=True)
        started = time.monotonic()
        try:
            subprocess.run(cmd, cwd=ROOT, env=ENV, check=True, stdout=subprocess.DEVNULL)
        except BaseException:
            item["status"] = "incomplete"
            raise
        else:
            item["status"] = "passed"
        finally:
            item["seconds"] = round(time.monotonic() - started, 2)
            save()

    save()
    try:
        endpoint = preflight(report)
        step("build and checks", "scripts/check.sh")
        step("process failures", sys.executable, "scripts/process_test.py")
        step("socket failures", sys.executable, "scripts/socket_test.py")
        try:
            exercise(step)
        except ValueError:
            current = "Docker context verification"
            raise
        for command in ("ids", "list"):
            step("native " + command, "./bloodstack", command, "--socket", str(endpoint), "--all")
        report["status"] = "passed"
        print("Integration checks passed. Manual release criteria remain open.")
        return 0
    except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError) as exc:
        report["status"] = "incomplete"
        report["stage"] = current
        report["error_type"] = type(exc).__name__
        print(f"Stopped at {current}: {exc}", file=sys.stderr)
        return 1
    finally:
        save()


if __name__ == "__main__":
    sys.exit(main())
