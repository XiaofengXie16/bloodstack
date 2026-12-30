"""Start, stop and inspect the always-on BloodStack Docker engine."""
import fcntl
import hashlib
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here.parent))
from guest_kernel import host_resources, select

build = here.parent / "build"
home = Path(os.getenv("BS_HOME", Path.home() / ".bloodstack"))
sock, pidfile, disk, log = home / "docker.sock", home / "engine.pid", home / "data.raw", home / "engine.log"
DISK_GIB = 256


def ping():
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.settimeout(2)
            s.connect(str(sock))
            s.sendall(b"GET /_ping HTTP/1.0\r\n\r\n")
            return b"200 OK" in s.recv(256)
    except OSError:
        return False


def running():
    """The engine holds this lock for its whole life, so a stale pid is never trusted."""
    try:
        fd = os.open(pidfile, os.O_RDWR)
    except FileNotFoundError:
        return None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return None
    except BlockingIOError:
        return int(os.read(fd, 32) or 0) or None
    finally:
        os.close(fd)


def pack(base, extra, target):
    """Append a small archive to a base ramdisk."""
    with tempfile.TemporaryDirectory(dir=build) as tmp:
        folder = Path(tmp)
        for name, source in extra.items():
            if source is None:
                (folder / name).touch()
            else:
                (folder / name).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(source, folder / name)
        if base:
            shutil.copyfile(base, folder / "out")
        with (folder / "out").open("ab") as out:
            out.write(bytes(-out.tell() % 4))
            names = sorted({str(p) for n in extra for p in [*Path(n).parents][-2::-1]} | set(extra), key=lambda n: (n.count("/"), n))
            subprocess.run(["cpio", "-o", "-H", "newc"], input="\n".join(names).encode() + b"\n", cwd=folder,
                           stdout=out, stderr=subprocess.DEVNULL, check=True)
        (folder / "out").rename(target)


def up():
    if running():
        print(f"Already running. export DOCKER_HOST=unix://{sock}")
        return 0
    base, small = build / "heavy/base.cpio", build / "engine-small.cpio"
    for path, fix in ((base, "sh runtime/heavy/prepare.sh"), (small, "sh runtime/engine/build.sh"), (build / "engine", "sh runtime/engine/build.sh")):
        if not path.exists():
            raise SystemExit(f"Missing {path.name}. Run {fix} first.")
    home.mkdir(mode=0o700, exist_ok=True)
    kernel, env = select(os.environ)
    cpus, memory = host_resources()
    env.setdefault("BS_CPUS", cpus)
    env.setdefault("BS_MEMORY_MIB", memory)
    env["BS_SMALL_RAMDISK"] = str(small)
    share = Path(os.getenv("BS_SHARE", Path.home())).resolve(strict=True)
    # The guest system lives on the data disk. Reinstall it only when its inputs change.
    stat = base.stat()
    version = hashlib.sha256(f"{stat.st_size}:{stat.st_mtime_ns}".encode() + (here / "init").read_bytes() + (build / "agent").read_bytes()).hexdigest()
    stamp = home / "system.version"
    installed = disk.exists() and stamp.exists() and stamp.read_text() == version
    if not disk.exists():
        with disk.open("xb") as f:
            os.fchmod(f.fileno(), 0o600)
            f.truncate(DISK_GIB << 30)
    lock = os.open(pidfile, os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    ramdisk, temporary = small, None
    try:
        if not installed:
            print("Installing the guest system", flush=True)
            stamp.unlink(missing_ok=True)
            temporary = build / f"engine-full-{os.getpid()}.cpio"
            pack(base, {"init": here / "init", "agent": build / "agent", "full": None}, temporary)
            ramdisk = temporary
        with log.open("wb") as out:
            process = subprocess.Popen([build / "engine", kernel, ramdisk, disk, sock, share], env=env, stdin=subprocess.DEVNULL,
                                       stdout=out, stderr=out, start_new_session=True, pass_fds=(lock,))
        os.ftruncate(lock, 0)
        os.pwrite(lock, str(process.pid).encode(), 0)
        deadline = time.monotonic() + 60
        while not ping():
            if process.poll() is not None or time.monotonic() > deadline:
                process.terminate()
                raise SystemExit("Engine failed to start.\n" + log.read_text(errors="replace")[-1500:])
            time.sleep(0.01)
        stamp.write_text(version)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)
        os.close(lock)
    print(f"Ready. export DOCKER_HOST=unix://{sock}")
    return 0


def down():
    pid = running()
    if not pid:
        print("Not running")
        return 0
    os.kill(pid, signal.SIGTERM)
    for _ in range(1500):
        if not running():
            print("Stopped")
            return 0
        time.sleep(0.02)
    raise SystemExit("Engine did not stop")


def status():
    pid = running()
    if not pid:
        print("stopped")
        return 3
    try:
        state = (home / "state").read_text()
    except FileNotFoundError:
        state = "starting"
    print(f"{state} pid={pid} socket={sock}")
    return 0


if __name__ == "__main__":
    actions = {"up": up, "down": down, "status": status}
    if len(sys.argv) != 2 or sys.argv[1] not in actions:
        raise SystemExit("Expected up, down or status")
    raise SystemExit(actions[sys.argv[1]]())
