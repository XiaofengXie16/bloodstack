"""Take new layers straight out of BuildKit's store and compress them while they arrive.

BuildKit's own export sends them through its client, which is slower and keeps several cores busy. This way
depends on where BuildKit keeps finished layers, so every surprise here only means that its export is used.
"""
from datetime import datetime, timezone
import json
import os
import re
import signal
import socket
import struct
import threading
import time

import archive

OUTPUT = "type=image,compression=uncompressed,oci-mediatypes=true"
SILENCE = 5  # Seconds without any data before giving up.


def suits(recipe, build_args):
    """Guess from the Dockerfile whether the store will have every layer. A wrong guess only costs time."""
    text = recipe.read_text(errors="replace")
    if "SOURCE_DATE_EPOCH" in text + " ".join(build_args):
        return False  # Only the export gives an image its own time.
    # BuildKit leaves the layers of a base image in the registry until a step changes files on top of them.
    stage = re.split(r"(?im)^[ \t]*FROM[ \t]+", text)[-1]
    steps = re.findall(r"(?im)^[ \t]*(?:RUN|COPY|ADD|WORKDIR)[ \t].*", stage)
    return stage.split()[:1] == ["scratch"] or any("--link" not in step for step in steps)


class Missing(Exception):
    pass


class Arriving:
    """A file that another process still receives. A thread would compete with compression for Python's lock."""

    def __init__(self, folder, path):
        self.path, self.have, self.ended, self.lock = path, 0, False, threading.Lock()
        with socket.socket(socket.AF_UNIX) as client:
            client.settimeout(SILENCE)
            client.connect(str(folder / "layers.sock"))
            client.sendall(path.name.encode() + b"\n")
            head = b""
            while len(head) < 8:
                part = client.recv(8 - len(head))
                if not part:
                    raise Missing("no answer")
                head += part
            self.size, = struct.unpack(">q", head)
            if self.size < 0:
                raise Missing(f"{path.name[:12]} is not in the store")
            with open(path, "xb") as file:
                parent = os.getpid()
                self.child = os.fork()
                if not self.child:
                    try:
                        self.receive(client, file, parent)
                    finally:
                        os._exit(0)  # The size of the file tells how it went.

    def receive(self, client, file, parent):
        buffer, left = memoryview(bytearray(archive.BLOCK)), self.size
        while left and os.getppid() == parent:
            count = client.recv_into(buffer[:left])
            if not count:
                return
            file.write(buffer[:count])
            file.flush()
            left -= count

    def wait(self, end):
        """Return when the file has everything before this position."""
        end = min(end, self.size)
        while self.have < end:
            with self.lock:
                self.ended = self.ended or os.waitpid(self.child, os.WNOHANG)[0] != 0
                ended, self.have = self.ended, os.stat(self.path).st_size
            if self.have < end:
                if ended:
                    raise Missing(f"{self.path.name[:12]} was cut short")
                time.sleep(0.002)

    def close(self):
        if not self.ended:
            os.kill(self.child, signal.SIGKILL)
            os.waitpid(self.child, 0)


def take(layers, folder, name, level, media=None):
    target = layers.path(name)
    if target.exists():
        return
    arriving = Arriving(folder, layers.export / target.name)
    try:
        if media in archive.GZIP and not layers.kept(name, level):
            layers.compressed({"digest": name, "mediaType": media}, level, arriving)
        else:
            arriving.wait(arriving.size)
            archive.check(arriving.path, name)
        arriving.path.chmod(0o444)
        os.replace(arriving.path, target)  # Its digest is right.
    finally:
        arriving.close()


def fetch(layers, folder, answer, level):
    """Put the image that the client just built into the layer folder, as its export does. Return whether that worked."""
    try:
        told = json.loads(answer.read_text())["containerimage.descriptor"]
        take(layers, folder, told["digest"], level)
        manifest = json.loads(layers.path(told["digest"]).read_text())
        for part in (manifest["config"], *manifest["layers"]):
            take(layers, folder, part["digest"], level, part["mediaType"])
        # The export adds the time and drops the name of the config.
        notes = {k: v for k, v in (told.get("annotations") or {}).items() if k != "config.digest"}
        notes.setdefault("org.opencontainers.image.created", datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"))
        order = ("mediaType", "digest", "size", "annotations", "platform")
        descriptor = {k: v for k in order if (v := dict(told, annotations=notes).get(k))}
        (layers.export / "index.json").write_text(json.dumps({"manifests": [descriptor]}))
        return True
    except Exception as error:  # Never fail a build that BuildKit's export can finish.
        print(f"Using BuildKit's export: {type(error).__name__}: {error}", flush=True)
        return False
