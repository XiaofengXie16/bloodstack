"""Check that BuildKit's stored copy of one project never supplies a file to another.

All files here have equal sizes and times, which BuildKit takes as unchanged.
Usage: python3 runtime/heavy/test_projects.py. It needs no registry access.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

root = Path(__file__).resolve().parents[2]
TIME = 1700000000


def write(folder, text, dockerfile="Dockerfile", target="/note"):
    (folder / dockerfile).parent.mkdir(parents=True, exist_ok=True)
    (folder / dockerfile).write_text(f"FROM scratch\nCOPY note {target}\n")
    (folder / "note").write_text(text)
    for path in (folder / dockerfile, folder / "note"):
        os.utime(path, (TIME, TIME))
    return folder


def main():
    failed = []
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp).resolve()
        (tmp / "tmp").mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith("BS_") or k == "BS_NET_DIR"}
        env.update(BS_CACHE_DIR=str(tmp / "cache"), BS_BUILDER_IDLE_SECONDS="60", TMPDIR=str(tmp / "tmp"),
                   PATH=f"{root / 'runtime'}:{env['PATH']}")
        outputs = iter(range(1000))

        def begin(folder, *options, **settings):
            output = tmp / f"{next(outputs)}.tar"
            process = subprocess.Popen(["bloodstack-vm", "build", folder, "--output", output, *options], env=dict(env, **settings),
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            return process, output

        def end(build):
            process, output = build
            text, _ = process.communicate(timeout=90)
            if process.returncode:
                sys.exit(text[-2000:])
            with tarfile.open(output) as archive:
                manifest, = json.load(archive.extractfile("manifest.json"))
                with tarfile.open(fileobj=archive.extractfile(manifest["Layers"][0])) as layer:
                    return {entry.name: layer.extractfile(entry).read().decode() for entry in layer if entry.isfile()}

        def check(name, pairs):
            wrong = [(got, want) for got, want in pairs if got != want]
            print("FAIL" if wrong else "PASS", name, f"{len(wrong)} of {len(pairs)} wrong", *wrong[:1], flush=True)
            if wrong:
                failed.append(name)

        try:
            same = [write(tmp / f"copy{i}/app", f"text{i}") for i in range(4)]
            check("folders with one name", [(end(begin(f)), {"note": f"text{i}"}) for _ in range(2) for i, f in enumerate(same)])
            group = [begin(f) for f in same]
            check("folders with one name, at once", [(end(b), {"note": f"text{i}"}) for i, b in enumerate(group)])

            link = tmp / "current"
            pairs = []
            for i in (0, 1, 0):
                link.unlink(missing_ok=True)
                link.symlink_to(same[i])
                pairs.append((end(begin(link)), {"note": f"text{i}"}))
            check("a link that changes its target", pairs)

            again = write(tmp / "again", "first")
            pairs = [(end(begin(again)), {"note": "first"})]
            shutil.rmtree(again)
            pairs.append((end(begin(write(again, "other"))), {"note": "other"}))
            check("a folder that was made again", pairs)

            old, new = write(tmp / "old", "old!!"), write(tmp / "new", "new!!")
            pairs = [(end(begin(old)), {"note": "old!!"}), (end(begin(new)), {"note": "new!!"})]
            old.rename(tmp / "older")
            new.rename(old)
            pairs += [(end(begin(old)), {"note": "new!!"}), (end(begin(tmp / "older")), {"note": "old!!"})]
            check("folders that were moved", pairs)

            two = write(write(tmp / "two", "both!", "a/Dockerfile", "/one"), "both!", "b/Dockerfile", "/two")
            check("two Dockerfiles with one name", [(end(begin(two, "-f", f"{f}/Dockerfile")), {n: "both!"})
                                                      for _ in range(2) for f, n in (("a", "one"), ("b", "two"))])
            (two / "a/Dockerfile.dockerignore").write_text("other\n")
            write(two, "both!", "a/Dockerfile", ". /all/")
            (two / "other").write_text("ignored")
            got = end(begin(two, "-f", "a/Dockerfile"))
            check("an ignore file beside the Dockerfile", [("all/other" in got, False), ("all/note" in got, True)])

            subprocess.run([sys.executable, root / "runtime/heavy/shared.py", "stop"], env=env, check=True)
            # A build in its own VM uses the same store.
            names = [write(tmp / name, name) for name in ("apple", "grape")]
            check("builds in their own VM", [(end(begin(f, BS_PROFILE_BUILD="1")), {"note": f.name}) for _ in range(2) for f in names])
            check("--cold", [(end(begin(f, "--cold")), {"note": f"text{i}"}) for i, f in enumerate(same[:2])])
            left = [str(p) for p in (tmp / "tmp").iterdir()]
            check("no temporary folder is left", [(left, [])])
        finally:
            subprocess.run([sys.executable, root / "runtime/heavy/shared.py", "stop"], env=env)
    if failed:
        sys.exit(1)
    print("PASS projects")


if __name__ == "__main__":
    main()
