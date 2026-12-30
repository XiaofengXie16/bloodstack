"""Write the image archive of a shared build on the Mac. Only layers that are new leave the builder.

The build client keeps uncompressed layers in a folder on the Mac, named by their digest. BuildKit skips
every layer that is already there. An archive is put together from these files, compressed on all cores.
"""
from collections import deque
from concurrent.futures import ThreadPoolExecutor
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import struct
import tarfile
import tempfile
import time
import zlib

GZIP = {"application/vnd.oci.image.layer.v1.tar": "application/vnd.oci.image.layer.v1.tar+gzip",
        "application/vnd.docker.image.rootfs.diff.tar": "application/vnd.docker.image.rootfs.diff.tar.gzip"}
BLOCK = 1 << 20
KEEP = 10 << 30  # Layers kept on the Mac between builds. The layers of the last build stay even if they need more.


def digest(data):
    return "sha256:" + hashlib.sha256(data).hexdigest()


def full_name(tag):
    """Return the tag as archives spell it for containerd, and as Docker shows it."""
    name, colon, version = tag.rpartition(":")
    if not colon or "/" in version:
        name, version = tag, "latest"
    domain, slash, rest = name.partition("/")
    if not slash or not ("." in domain or ":" in domain or domain == "localhost"):
        domain, rest = "docker.io", name
    if domain == "index.docker.io":
        domain = "docker.io"
    if domain == "docker.io":
        rest = rest.removeprefix("library/")
        return f"docker.io/{rest if '/' in rest else 'library/' + rest}:{version}", f"{rest}:{version}"
    return (f"{domain}/{rest}:{version}",) * 2


def compact(value):
    return json.dumps(value, separators=(",", ":")).encode()


class Layers:
    """The layer folder, protected from cleanup while a build uses it."""

    def __init__(self, folder):
        self.began = time.time()
        self.root = folder / "layers"
        self.blobs = self.root / "blobs"
        self.gzip = self.root / "gzip"
        for path in (self.blobs / "sha256", self.gzip):
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.lock = os.open(self.root / "lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        fcntl.flock(self.lock, fcntl.LOCK_SH)
        # The client writes unfinished layers and its index here, and renames whole layers into the shared folder.
        self.export = Path(tempfile.mkdtemp(prefix="build-", dir=self.root))
        (self.export / "blobs").symlink_to(self.blobs)

    def __enter__(self):
        return self

    def __exit__(self, *_):
        shutil.rmtree(self.export, ignore_errors=True)
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.clean()
        except BlockingIOError:
            pass  # Another build is using the folder. The last one cleans up.
        finally:
            os.close(self.lock)

    def clean(self):
        """Remove leftovers of killed builds, then the layers that were unused for the longest time.

        Keep what this build used. Otherwise the next build of an image above the limit sends it all again.
        """
        for path in self.root.glob("build-*"):
            shutil.rmtree(path, ignore_errors=True)
        for path in self.gzip.glob("new-*"):
            path.unlink(missing_ok=True)
        files = [(p, p.stat()) for folder in (self.blobs / "sha256", self.gzip) for p in folder.iterdir()]
        total = sum(s.st_size for _, s in files)
        for path, info in sorted(files, key=lambda f: f[1].st_mtime):
            if total <= KEEP or info.st_mtime >= self.began:
                break
            path.unlink(missing_ok=True)
            total -= info.st_size

    def path(self, name):
        kind, value = name.split(":")
        if kind != "sha256" or len(value) != 64 or not value.isalnum():
            raise RuntimeError("Unexpected layer name")
        return self.blobs / "sha256" / value

    def kept(self, name, level):
        """Return the file name of a layer's gzip form, which ends with its own digest."""
        prefix = f"{level}-{name[7:]}-"
        return next((name for name in os.listdir(self.gzip) if name.startswith(prefix)), None)

    def compressed(self, layer, level, arriving=None):
        """Return the gzip form of an uncompressed layer. Equal content is compressed only once."""
        name = None if arriving else self.kept(layer["digest"], level)
        if not name:
            handle, temporary = tempfile.mkstemp(prefix="new-", dir=self.gzip)
            try:
                with open(handle, "wb") as out:
                    source = arriving.path if arriving else self.path(layer["digest"])
                    name = f"{level}-{layer['digest'][7:]}-" + compress(source, layer["digest"], out, level, arriving)
                os.replace(temporary, self.gzip / name)
            except BaseException:
                os.unlink(temporary)
                raise
        path = self.gzip / name
        return dict(layer, mediaType=GZIP[layer["mediaType"]], digest="sha256:" + name.rpartition("-")[2], size=path.stat().st_size), path


class Damaged(Exception):
    """A kept file is missing or has other content than its name says. It has been removed."""

    def __init__(self, path):
        path.unlink(missing_ok=True)
        super().__init__(f"A kept layer was damaged: {path.name[:80]}")


class Checked:
    """Read a kept file and compare it with its digest at the end, so that a damaged one is never shipped."""

    def __init__(self, path, name):
        self.path, self.name, self.hash = path, name, hashlib.sha256()
        try:
            self.file = open(path, "rb")
        except FileNotFoundError:
            raise Damaged(path)

    def read(self, size=-1):
        data = self.file.read(size)
        self.hash.update(data)
        return data

    def finish(self):
        self.file.close()
        if "sha256:" + self.hash.hexdigest() != self.name:
            raise Damaged(self.path)


def check(path, name):
    file = Checked(path, name)
    while file.read(BLOCK):
        pass
    file.finish()


def compress(source, name, out, level, arriving=None):
    """Write one gzip stream made by all cores, and return its SHA-256. The result depends only on the input.

    The source may still be arriving. Then each block waits for its part.
    """
    checksum = hashlib.sha256()

    def emit(data):
        checksum.update(data)
        out.write(data)

    size = arriving.size if arriving else source.stat().st_size
    wait = arriving.wait if arriving else lambda end: None
    with open(source, "rb") as file, ThreadPoolExecutor(os.cpu_count()) as pool:
        def deflate(start):
            wait(start + BLOCK)
            before = min(start, 32768)  # Each block may refer to the text before it, so splitting costs no size.
            data = memoryview(os.pread(file.fileno(), BLOCK + before, start - before))
            worker = zlib.compressobj(level, zlib.DEFLATED, -15, 9, zlib.Z_DEFAULT_STRATEGY, data[:before])
            last = start + BLOCK >= size
            return worker.compress(data[before:]) + worker.flush(zlib.Z_FINISH if last else zlib.Z_SYNC_FLUSH)

        def checked():
            whole, value = Checked(source, name), 0
            for start in range(0, size, BLOCK):
                wait(start + BLOCK)
                value = zlib.crc32(whole.read(BLOCK), value)
            whole.finish()
            return value

        total = pool.submit(checked)
        emit(b"\x1f\x8b\x08\0\0\0\0\0\0\xff")
        waiting = deque()
        for start in range(0, max(size, 1), BLOCK):
            waiting.append(pool.submit(deflate, start))
            if len(waiting) >= 64:
                emit(waiting.popleft().result())
        for block in waiting:
            emit(block.result())
        emit(struct.pack("<II", total.result(), size & 0xffffffff))
    return checksum.hexdigest()


def write(layers, tag, level):
    """Write the image that the client just exported as an archive in its export folder.

    It is a Docker archive and an OCI layout, with the same members that BuildKit writes.
    """
    def small(name):
        source = Checked(layers.path(name), name)
        data = source.read()
        source.finish()
        return data

    try:
        index = json.loads((layers.export / "index.json").read_text())
        descriptor, = index["manifests"]
        text = small(descriptor["digest"])
        manifest = json.loads(text)
        config = manifest["config"]["digest"]
        files = {config: small(config)}
        for i, layer in enumerate(manifest["layers"]):
            path = layers.path(layer["digest"])
            os.utime(path)  # Cleanup removes the layers that were unused for the longest time.
            if layer["mediaType"] in GZIP:  # Layers from a registry stay as they are.
                layer, path = layers.compressed(layer, level)
                os.utime(path)
                manifest["layers"][i] = layer
                text = json.dumps(manifest, indent=2).encode()  # BuildKit's style.
            files[layer["digest"]] = path
    except FileNotFoundError as error:
        raise Damaged(Path(error.filename))
    files[digest(text)] = text
    name = lambda value: "blobs/" + value.replace(":", "/")
    full, short = full_name(tag)
    notes = dict(descriptor.get("annotations") or {})
    notes.update({"io.containerd.image.name": full, "org.opencontainers.image.ref.name": full.rpartition(":")[2]})
    notes = dict(sorted(notes.items()))
    descriptor.update(digest=digest(text), size=len(text), annotations=notes)
    entries = {name(value): data for value, data in files.items()}
    entries["index.json"] = compact({"schemaVersion": 2, "mediaType": "application/vnd.oci.image.index.v1+json", "manifests": [descriptor]})
    entries["manifest.json"] = compact([{"Config": name(config), "RepoTags": [short],
                                         "Layers": [name(layer["digest"]) for layer in manifest["layers"]]}])
    entries["oci-layout"] = b'{"imageLayoutVersion":"1.0.0"}'
    ready = layers.export / "image.tar"
    with ready.open("wb") as out, tarfile.open(fileobj=out, mode="w|", format=tarfile.GNU_FORMAT, bufsize=BLOCK, copybufsize=8 * BLOCK) as archive:
        for folder in ("blobs", "blobs/sha256"):
            entry = tarfile.TarInfo(folder)
            entry.type, entry.mode = tarfile.DIRTYPE, 0o755
            archive.addfile(entry)
        for path, data in sorted(entries.items()):
            entry = tarfile.TarInfo(path)
            entry.mode = 0o644 if path in ("index.json", "manifest.json") else 0o444
            if isinstance(data, Path):
                source = Checked(data, "sha256:" + path.rpartition("/")[2])
                entry.size = os.fstat(source.file.fileno()).st_size
                archive.addfile(entry, source)
                source.finish()
            else:
                entry.size = len(data)
                archive.addfile(entry, io.BytesIO(data))
    return ready
