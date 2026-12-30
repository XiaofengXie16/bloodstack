"""Check that an image holds exactly the files of its context, or that the build fails.

Usage: python3 runtime/heavy/test_context.py. It needs no registry access.
"""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import threading

root = Path(__file__).resolve().parents[2]


def build(context, output, *options):
    return subprocess.run([root / "bloodstack", "vm", "build", context, *options, "--output", output],
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)


def image_files(path):
    """Return the hash and mode of each regular file, following hard links, and the target of each symbolic link."""
    found = {}
    with tarfile.open(path) as archive:
        manifest, = json.load(archive.extractfile("manifest.json"))
        for name in manifest["Layers"]:
            with tarfile.open(fileobj=archive.extractfile(name)) as layer:
                for entry in layer:
                    key = entry.name.removeprefix("data/")
                    if entry.issym():
                        found[key] = entry.linkname
                    elif entry.isfile() or entry.islnk():
                        found[key] = hashlib.sha256(layer.extractfile(entry).read()).hexdigest(), entry.mode & 0o777
    return found


def context_files(data):
    found = {}
    for path in data.rglob("*"):
        key = str(path.relative_to(data))
        if path.is_symlink():
            found[key] = os.readlink(path)
        elif path.is_file():
            found[key] = hashlib.sha256(path.read_bytes()).hexdigest(), path.stat().st_mode & 0o777
    return found


def main():
    os.environ["PATH"] = f"{root / 'runtime'}:{os.environ['PATH']}"
    failed = []

    def check(name, ok, detail=""):
        print("PASS" if ok else "FAIL", name, detail, flush=True)
        if not ok:
            failed.append(name)

    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        context, other = tmp / "project", tmp / "other project"
        data = context / "data"
        data.mkdir(parents=True)
        other.mkdir()
        (context / "Dockerfile").write_text("FROM scratch\nCOPY data/ /data/\n")

        for number in range(500):
            (data / f"file{number}").write_bytes(os.urandom(1000 + number))
            os.link(data / f"file{number}", other / f"file{number}")
        deep = data / ("long folder name " * 6) / ("long folder name " * 6)
        deep.mkdir(parents=True)
        (deep / ("long file name " * 10)).write_text("long")
        (data / "é 文件").write_text("name")
        (data / "empty").touch()
        (data / "link").symlink_to("file1")
        (data / "open").write_text("mode")
        (data / "open").chmod(0o666)
        (data / "run").write_text("mode")
        (data / "run").chmod(0o775)
        expected = context_files(data)

        stop = threading.Event()

        def use_other_names():
            while not stop.is_set():
                for path in other.iterdir():
                    path.read_bytes()

        reader = threading.Thread(target=use_other_names)
        reader.start()
        try:
            cache = tmp / "cache"
            cache.mkdir()
            os.environ["BS_CACHE_DIR"] = str(cache)
            busy = open(cache / "lock", "w")
            fcntl.flock(busy, fcntl.LOCK_EX)  # Without --cold, the last build now falls back to its own VM.
            for number, options in enumerate((["--cold"], ["--cold"], ["--cold"], [])):
                output = tmp / f"linked{number}.tar"
                result = build(context, output, *options)
                if result.returncode:
                    check("files hard linked elsewhere", False, result.stdout[-400:])
                    continue
                actual = image_files(output)
                wrong = [key for key in expected.keys() | actual.keys() if expected.get(key) != actual.get(key)]
                check("files hard linked elsewhere", not wrong, f"{options} {len(wrong)} of {len(expected)} differ {wrong[:3]}")
        finally:
            stop.set()
            reader.join()

        # The attributes of this file can be read, its contents cannot. BuildKit's own check misses that.
        (data / "secret").write_text("unreadable")
        subprocess.run(["/bin/chmod", "+a", "everyone deny read", data / "secret"], check=True)
        output = tmp / "unreadable.tar"
        result = build(context, output, "--cold")
        check("an unreadable file fails the build", result.returncode and not output.exists(),
              result.stdout.strip().splitlines()[-1])
    if failed:
        sys.exit(1)
    print("PASS context")


if __name__ == "__main__":
    main()
