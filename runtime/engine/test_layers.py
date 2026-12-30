"""Check that image layers are stored without waiting, and that layers written by older engines stay intact.

Usage: BS_HOME=/tmp/bs-layers python3 runtime/engine/test_layers.py. Starts and stops the engine of that folder and
removes only bs-layers-* objects. BS_HOME must be set, because an engine with other images can fail the first check.
"""
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid

vm = Path(__file__).resolve().parents[1] / "bloodstack-vm"
if "BS_HOME" not in os.environ: sys.exit("Set BS_HOME to a folder for this test")
env = {k: v for k, v in os.environ.items() if not k.startswith(("DOCKER_", "BUILDX_"))}
env["DOCKER_HOST"] = f"unix://{os.environ['BS_HOME']}/docker.sock"
image = os.getenv("TEST_IMAGE", "alpine:3.22")


def run(*args, ok=True):
    r = subprocess.run([str(a) for a in args], env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    if ok and r.returncode: sys.exit(f"FAIL {' '.join(map(str, args[:6]))}\n{r.stdout[-2000:]}")
    return r.stdout.strip()


def check(what, good):
    if not good: sys.exit(f"FAIL {what}")
    print("PASS", what, flush=True)


def native(): return '"Native Overlay Diff","true"' in run("docker", "info", "--format", "{{json .DriverStatus}}")
def on_vm(script): return run("docker", "run", "--rm", "--privileged", "--pid=host", "-v", "/:/host", image, "sh", "-ec", script)


def restart():
    run(vm, "down")
    run(vm, "up")


try:
    run(vm, "up")
    check("a disk without old layers stores layers directly", native())
    with tempfile.TemporaryDirectory() as folder:
        Path(folder, "Dockerfile").write_text(f"FROM {image}\nCOPY id /id\n")
        times = []
        for i in range(10):
            Path(folder, "id").write_text(uuid.uuid4().hex)
            time.sleep(0.13 * (i % 5))
            start = time.monotonic()
            run("docker", "build", "-t", "bs-layers-image", folder)
            times.append(time.monotonic() - start)
        times.sort()
        # Waiting for the next full second spreads the times over a whole second.
        check(f"builds take equally long: {times[1]:.2f} to {times[8]:.2f} s", times[8] - times[1] < 0.25)

    # Write a layer as an older engine did: only the changed owner and mode, with the content still in the image.
    on_vm("for p in metacopy redirect_dir; do echo Y >/host/sys/module/overlay/parameters/$p; done")
    run("docker", "run", "-d", "--name", "bs-layers-old", image, "sleep", "1000000")
    before = run("docker", "exec", "bs-layers-old", "sh", "-c",
                 "sha256sum /bin/busybox; chmod 711 /bin/busybox; mv /etc/apk /apk; cat /apk/repositories")
    on_vm("rm /host/plain-layers")
    restart()
    check("a disk with old layers keeps the setting they need", not native())
    run("docker", "start", "bs-layers-old")
    after = run("docker", "exec", "bs-layers-old", "sh", "-c", "sha256sum /bin/busybox; cat /apk/repositories")
    check("old layers stay intact", before == after)
    run("docker", "commit", "bs-layers-old", "bs-layers-commit")
    check("images made from them are intact", before == run(
        "docker", "run", "--rm", "bs-layers-commit", "sh", "-c", "sha256sum /bin/busybox; cat /apk/repositories"))
    restart()
    check("the setting stays while old layers exist", not native())
    run("docker", "rm", "-f", "bs-layers-old")
    run("docker", "rmi", "-f", "bs-layers-commit")
    restart()
    check("without old layers they are stored directly again", native())
finally:
    run("docker", "rm", "-f", "bs-layers-old", ok=False)
    run("docker", "rmi", "-f", "bs-layers-image", "bs-layers-commit", ok=False)
    run(vm, "down", ok=False)
