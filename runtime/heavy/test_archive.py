"""Check archives and layer reuse without a VM, a registry or Docker."""
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import tarfile
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import archive

OCI = "application/vnd.oci.image.layer.v1.tar"


def passed(name):
    print(f"PASS {name}", flush=True)


def tar(name, data):
    out = io.BytesIO()
    with tarfile.open(fileobj=out, mode="w") as file:
        entry = tarfile.TarInfo(name)
        entry.size = len(data)
        file.addfile(entry, io.BytesIO(data))
    return out.getvalue()


def export(layers, contents, kinds=None):
    """Leave files as the build client does."""
    def put(data):
        path = layers.path(archive.digest(data))
        if not path.exists():
            path.write_bytes(data)
            path.chmod(0o444)
        return {"digest": archive.digest(data), "size": len(data)}
    kinds = kinds or [OCI] * len(contents)
    diffs = [archive.digest(gzip.decompress(c) if k.endswith("gzip") else c) for c, k in zip(contents, kinds)]
    config = put(json.dumps({"rootfs": {"type": "layers", "diff_ids": diffs}}).encode())
    manifest = put(json.dumps({"schemaVersion": 2, "config": config,
                               "layers": [dict(put(c), mediaType=k) for c, k in zip(contents, kinds)]}).encode())
    (layers.export / "index.json").write_text(json.dumps({"manifests": [manifest]}))


def verify(data, contents, tag):
    """Every blob has its name's digest, every link resolves, and layers have the original content."""
    with tarfile.open(fileobj=io.BytesIO(data)) as file:
        blobs = {m.name: file.extractfile(m).read() for m in file if m.isfile()}
    for name, blob in blobs.items():
        assert not name.startswith("blobs/") or hashlib.sha256(blob).hexdigest() == name.rpartition("/")[2]
    entry, = json.loads(blobs["manifest.json"])
    descriptor, = json.loads(blobs["index.json"])["manifests"]
    manifest = json.loads(blobs["blobs/" + descriptor["digest"].replace(":", "/")])
    assert ["blobs/" + l["digest"].replace(":", "/") for l in manifest["layers"]] == entry["Layers"] and entry["RepoTags"] == [tag]
    found = [blobs[name] for name in entry["Layers"]]
    assert [len(f) for f in found] == [l["size"] for l in manifest["layers"]]
    assert [gzip.decompress(f) if f[:2] == b"\x1f\x8b" else f for f in found] == contents
    return manifest


with tempfile.TemporaryDirectory() as tmp:
    folder = Path(tmp)
    source, target = folder / "source", folder / "target"
    text = " ".join(random.Random(1).choices([f"word{i}" for i in range(5000)], k=600_000)).encode()
    for data in (b"", b"a", text[:archive.BLOCK], text[:archive.BLOCK + 1], text, bytes(5 << 20), random.Random(2).randbytes(3 << 20)):
        source.write_bytes(data)
        for level in (1, 6, 9):
            with target.open("wb") as out:
                name = archive.compress(source, archive.digest(data), out, level)
            packed = target.read_bytes()
            assert name == hashlib.sha256(packed).hexdigest() and gzip.decompress(packed) == data
            assert subprocess.run(["/usr/bin/gzip", "-dc", target], stdout=subprocess.PIPE, check=True).stdout == data
            assert len(packed) <= len(gzip.compress(data, level)) * 1.01 + 64
    passed("parallel gzip gives one valid stream of the usual size")

    names = {"a": ("docker.io/library/a:latest", "a:latest"), "me/a:1": ("docker.io/me/a:1", "me/a:1"),
             "localhost:5000/a": ("localhost:5000/a:latest",) * 2, "ghcr.io/x/a:v2": ("ghcr.io/x/a:v2",) * 2,
             "docker.io/library/a:3": ("docker.io/library/a:3", "a:3"), "localhost/a": ("localhost/a:latest",) * 2}
    assert {tag: archive.full_name(tag) for tag in names} == names
    passed("tags are written like Docker writes them")

    contents = [tar("one", text), tar("two", b"2"), tar("three", b"3" * 100)]
    pulled = gzip.compress(contents[0])
    with archive.Layers(folder / "cache") as layers:
        export(layers, [pulled, *contents[1:]], [OCI + "+gzip", OCI, OCI])
        first = archive.write(layers, "a", 6).read_bytes()
        manifest = verify(first, contents, "a:latest")
        assert manifest["layers"][0]["digest"] == archive.digest(pulled), "a pulled layer changed"
        assert archive.write(layers, "a", 6).read_bytes() == first
        passed("archives are complete and repeatable, and pulled layers stay as they were")

        # The same layer on top of another one is not compressed again.
        before = set(os.listdir(layers.gzip))
        compress, archive.compress = archive.compress, None
        export(layers, [contents[2], contents[1]])
        verify(archive.write(layers, "a", 6).read_bytes(), [contents[2], contents[1]], "a:latest")
        archive.compress = compress
        assert set(os.listdir(layers.gzip)) == before
        passed("equal layers are compressed once, wherever they are in an image")

        # Every kind of kept file, damaged in every way, is noticed, removed and made again.
        def make():
            export(layers, [pulled, *contents[1:]], [OCI + "+gzip", OCI, OCI])
        make()
        archive.write(layers, "a", 6)
        used = [p for d in (layers.blobs / "sha256", layers.gzip) for p in d.iterdir()]
        noticed = 0
        for path in used:
            good = path.read_bytes()
            for bad in (good[:-1], good + b"x", b"", good[:len(good) // 2] + bytes([good[len(good) // 2] ^ 1]) + good[len(good) // 2 + 1:], None):
                path.unlink(missing_ok=True)
                if bad is not None:
                    path.write_bytes(bad)
                for name in [n for n in os.listdir(layers.gzip) if layers.gzip / n != path]:
                    (layers.gzip / name).unlink()  # Force the use of the uncompressed file.
                for attempt in range(3):
                    try:
                        data = archive.write(layers, "a", 6).read_bytes()
                        break
                    except archive.Damaged:
                        noticed += 1
                        assert not path.exists()
                        make()
                assert data == first, path.name
                path.exists() or path.write_bytes(good)
        assert noticed >= 20, noticed
        passed("a damaged or missing kept file is made again and never shipped")

        # Two projects whose layers have equal names, sizes and times. Only the digest of the content decides.
        os.utime(layers.path(archive.digest(contents[1])), (1700000000, 1700000000))
        twins = [[tar("app/note", b"project A")], [tar("app/note", b"project B")]]
        assert len(twins[0][0]) == len(twins[1][0])
        kept = {}
        for name, layer in zip("ab", twins):
            export(layers, layer)
            for path in layers.blobs.glob("sha256/*"):
                os.utime(path, (1700000000, 1700000000))
            kept[name] = verify(archive.write(layers, "app", 6).read_bytes(), layer, "app:latest")["layers"][0]["digest"]
        assert kept["a"] != kept["b"]
        # Even files that were exchanged on disk are noticed, for both forms of a layer.
        raw = [layers.path(archive.digest(l[0])) for l in twins]
        packed = [next(p for p in layers.gzip.iterdir() if p.name.endswith(kept[n][7:])) for n in "ab"]
        for one, two in (raw, packed):
            if one in raw:
                [p.unlink() for p in packed]
            a, b = one.read_bytes(), two.read_bytes() if two.exists() else b""
            for path, data in ((one, b), (two, a)):
                path.unlink()
                path.write_bytes(data)
            for layer in twins:
                export(layers, layer)
                while True:
                    try:
                        data = archive.write(layers, "app", 6).read_bytes()
                        break
                    except archive.Damaged:
                        export(layers, layer)
                verify(data, layer, "app:latest")
        passed("layers of two projects with equal names, sizes and times are never exchanged")

        # A build that ends while this one runs must not clean up. Later, only recently used layers stay.
        orphan = layers.root / "build-killed"
        orphan.mkdir()
        with archive.Layers(folder / "cache"):
            pass
        assert orphan.exists() and layers.export.exists()
        old = layers.path(archive.digest(pulled))
        os.utime(old, (1, 1))
        archive.KEEP = sum(p.stat().st_size for d in (layers.blobs / "sha256", layers.gzip) for p in d.iterdir()) - 1
    assert not orphan.exists() and not old.exists() and layers.path(archive.digest(contents[1])).exists()
    assert not list(layers.root.glob("build-*"))
    passed("cleanup waits for other builds and removes the oldest layers")

    archive.KEEP = 0
    with archive.Layers(folder / "cache") as layers:
        export(layers, contents)
        archive.write(layers, "a", 6)
        used = {p for d in (layers.blobs / "sha256", layers.gzip) for p in d.iterdir() if p.stat().st_mtime >= layers.began}
        assert len(used) >= 2 * len(contents)
    assert {p for d in (layers.blobs / "sha256", layers.gzip) for p in d.iterdir()} == used
    with archive.Layers(folder / "cache"):
        pass
    assert not [p for d in (layers.blobs / "sha256", layers.gzip) for p in d.iterdir()]
    passed("an image above the limit stays until another build ends")
