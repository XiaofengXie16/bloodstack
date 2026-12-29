"""Compare metadata-heavy source transfer, including host staging and guest extraction."""
import json
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile
import time

root = Path(__file__).resolve().parents[3]
env = dict(os.environ, PATH=str(root / "runtime") + os.pathsep + os.environ["PATH"])
rows = []
with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    ctx = folder / "project"
    ctx.mkdir()
    (ctx / "Dockerfile").write_text("FROM scratch\nCOPY src /src\n")
    (ctx / ".dockerignore").write_text("src/ignored\n")
    expected = {}
    for i in range(4096):
        name = f"src/lib{i // 64}/file{i}.js"
        data = f"export const id = {i};\n".encode()
        item = ctx / name
        item.parent.mkdir(parents=True, exist_ok=True)
        item.write_bytes(data)
        expected[name] = data
    (ctx / "src/ignored").write_text("should be absent")
    for i, packed in enumerate("011001"):
        image = folder / f"{i}.tar"
        start = time.monotonic()
        result = subprocess.run([root / "bloodstack", "vm", "build", ctx, "--output", image],
                                env=dict(env, BS_PACK_CONTEXT=packed), stdout=subprocess.PIPE, text=True)
        elapsed = time.monotonic() - start
        if result.returncode:
            raise SystemExit(result.stdout[-1200:])
        with tarfile.open(image) as outer:
            manifest, = json.load(outer.extractfile("manifest.json"))
            with tarfile.open(fileobj=outer.extractfile(manifest["Layers"][0]),mode="r|*") as layer:
                files = {member.name: layer.extractfile(member).read() for member in layer if member.isfile()}
                if files != expected:
                    raise SystemExit("Unexpected layer contents")
        rows.append(dict(packed=bool(int(packed)), seconds=round(elapsed,3), files=len(files)))
print(json.dumps(rows, indent=2))
