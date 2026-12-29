"""Prepare a trusted local Linux/arm64 image as a separate guest root."""
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import tempfile

BUILD = Path(__file__).resolve().parent / "build"
DOCKER = ["docker", "--context", "orbstack"]


def archive(ref):
    return BUILD / (hashlib.sha256(ref.encode()).hexdigest() + ".cpio")


def prepare(ref):
    if not ref or ref.startswith("-"):
        raise SystemExit("Expected an image reference")
    endpoint = subprocess.check_output(DOCKER + ["context", "inspect", "orbstack",
        "--format", "{{.Endpoints.docker.Host}}"], text=True).strip()
    if endpoint != "unix://" + str(Path.home() / ".orbstack/run/docker.sock"):
        raise SystemExit("Expected local OrbStack")
    info = json.loads(subprocess.check_output(DOCKER + ["image", "inspect", ref]))[0]
    if (info["Os"], info["Architecture"]) != ("linux", "arm64"):
        raise SystemExit("Expected a linux/arm64 image")
    BUILD.mkdir(exist_ok=True)
    cid = subprocess.check_output(DOCKER + ["create", "--network", "none",
        "--entrypoint", "/bin/sh", info["Id"]], text=True).strip()
    try:
        with tempfile.TemporaryDirectory(dir=BUILD) as tmp:
            path = Path(tmp) / "image.cpio"
            with path.open("wb") as out, subprocess.Popen(DOCKER + ["export", cid],
                                                         stdout=subprocess.PIPE) as export:
                try:
                    subprocess.run(DOCKER + ["run", "--rm", "-i", "--network", "none",
                        "alpine:3.22", "sh", "-ec", """
mkdir /image
tar -xf - -C /image
cd /
test -e image/bin/sh
find image -xdev -print0 > /manifest
cpio -0 -o -H newc </manifest
"""], stdin=export.stdout, stdout=out, check=True)
                finally:
                    export.stdout.close()
                if export.wait():
                    raise RuntimeError("Image export failed")
            path.replace(archive(ref))
            print(ref, info["Id"])
    finally:
        subprocess.run(DOCKER + ["rm", "-v", cid], stdout=subprocess.DEVNULL, check=True)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: python3 runtime/image.py IMAGE")
    prepare(sys.argv[1])
