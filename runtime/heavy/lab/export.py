"""Measure export separately using a local binary layer and no registry."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile
import tempfile
import time

root = Path(__file__).resolve().parents[3]
env = dict(os.environ, PATH=str(root / "runtime") + os.pathsep + os.environ["PATH"])
env.pop("BS_GZIP_LEVEL", None)
rows = []
with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    ctx = folder / "app"
    ctx.mkdir()
    (ctx / "Dockerfile").write_text("FROM scratch\nCOPY binary /binary\n")
    # A real executable from the locally prepared toolchain.
    with (ctx / "binary").open("wb") as f:
        subprocess.run(["docker", "--context", "orbstack", "run", "--rm", "--network", "none",
                        "--entrypoint", "cat", "moby/buildkit@sha256:806a47f64ca083ba5729962932a9a5221cce2caf09948e20e671161835091f0c",
                        "/usr/bin/buildkitd"], stdout=f, check=True)
    expected = hashlib.sha256((ctx / "binary").read_bytes()).digest()
    for i, level in enumerate([None, "1", "1", None, None, "1"]):
        opts = dict(env, BS_GZIP_LEVEL=level) if level else env
        image = folder / f"{i}.tar"
        start = time.monotonic()
        result = subprocess.run([root / "bloodstack", "vm", "build", ctx, "--output", image],
                                env=opts, stdout=subprocess.PIPE, text=True, check=True)
        elapsed = time.monotonic() - start
        with tarfile.open(image) as outer:
            manifest, = json.load(outer.extractfile("manifest.json"))
            with tarfile.open(fileobj=outer.extractfile(manifest["Layers"][0])) as layer:
                if hashlib.sha256(layer.extractfile("binary").read()).digest() != expected:
                    raise SystemExit("Exported binary differs from input")
        rows.append(dict(level=level or "default", seconds=round(elapsed,3),
                         export=re.findall(r"exporting layers ([0-9.]+)s done",result.stdout),
                         bytes=image.stat().st_size, verified=True))
print(json.dumps(rows, indent=2))
