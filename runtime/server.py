#!/usr/bin/env python3
"""Single-user local VM service for short, trusted Alpine jobs."""
import argparse
import shutil
import tempfile
from image import archive
import base64
import os
import signal
import socket
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build"
KERNEL = Path(os.getenv("BS_KERNEL", Path.home() /
              "Library/Application Support/com.apple.container/kernels/default.kernel-arm64"))
SOCKET = os.getenv("BS_SOCKET", str(BUILD / "engine.sock"))
LIMIT = 8 * 1024 * 1024


def transaction(vm, request):
    # If the guest stalls or framing is lost, discard the whole VM.
    signal.alarm(20)
    try:
        vm.stdin.write(request)
        vm.stdin.flush()
        status = vm.stdout.readline(5)
        if not status.endswith(b"\n") or not 0 <= int(status) <= 255:
            raise RuntimeError("Invalid guest status")
        parts = [vm.stdout.readline(LIMIT + 1) for _ in range(2)]
        if any(not line.endswith(b"\n") for line in parts):
            raise RuntimeError("Missing or oversized response")
        return status + b"".join(parts)
    finally:
        signal.alarm(0)


def serve(args):
    parser = argparse.ArgumentParser(prog="bloodstack vm serve", allow_abbrev=False)
    project = parser.add_mutually_exclusive_group()
    project.add_argument("--project")
    project.add_argument("--project-rw")
    parser.add_argument("--network", action="store_true")
    parser.add_argument("--image")
    options = parser.parse_args(args)
    mode = "rw" if options.project_rw else "ro" if options.project else "none"
    directory = Path(options.project_rw or options.project or ".").resolve(strict=True)
    if not directory.is_dir():
        parser.error("Expected a project directory")
    network = "nat" if options.network else "offline"
    guest = "image" if options.image else "base"
    deps = "snapshot" if os.getenv("BS_SNAPSHOT_DEPS") == "1" else "live"
    if deps == "snapshot" and (mode == "none" or not (directory / "node_modules").is_dir()
                               or (directory / "node_modules").is_symlink()):
        parser.error("BS_SNAPSHOT_DEPS requires a project with a local node_modules directory")
    if os.getenv("BS_STAGE") == "1":
        if deps != "snapshot" or mode != "rw" or guest != "image":
            parser.error("Staging needs --project-rw, --image and BS_SNAPSHOT_DEPS=1")
        deps = "staged"
    ramdisk = BUILD / "root.cpio"
    combined = None
    if options.image:
        image = archive(options.image)
        if not image.is_file():
            parser.error("Prepare the image with python3 runtime/image.py IMAGE first")
        combined = tempfile.NamedTemporaryFile(dir=BUILD)
        for path in (ramdisk, image):
            with path.open("rb") as part:
                shutil.copyfileobj(part, combined)
            combined.write(bytes(-combined.tell() % 4))
        combined.flush()
        ramdisk = combined.name
    command = [BUILD / "boot", KERNEL, ramdisk, "--serve", mode, directory, network, guest, deps]

    def expired(*_):
        raise TimeoutError("Guest timed out")
    signal.signal(signal.SIGALRM, expired)
    os.umask(0o077)
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(SOCKET)
        vm = None
        try:
            vm = subprocess.Popen(command,
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE)
            signal.alarm(20)
            expected = f"READY {mode} {network} {guest} {deps}\n".encode()
            line = vm.stdout.readline(256)
            if line != expected:
                raise RuntimeError(f"Guest configuration failed ({line!r}). Check runtime/prepare.sh and runtime/build.sh")
            if combined:
                combined.close()
            signal.alarm(0)
            server.listen(8)
            print("READY", flush=True)
            while True:
                conn, _ = server.accept()
                with conn:
                    conn.settimeout(5)
                    try:
                        with conn.makefile("rb") as stream:
                            request = stream.readline(4097)
                        if request == b"stop\n":
                            vm.communicate(request, timeout=5)
                            return vm.returncode
                        if len(request) > 4096 or not request.endswith(b"\n"):
                            continue
                        base64.b64decode(request[:-1], validate=True)
                    except (OSError, ValueError):
                        continue
                    response = transaction(vm, request)
                    try:
                        conn.sendall(response)
                    except OSError:
                        pass
        finally:
            signal.alarm(0)
            if vm is not None:
                vm.kill()
                vm.wait()
            Path(SOCKET).unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(serve(sys.argv[1:]))
