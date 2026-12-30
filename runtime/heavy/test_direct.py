"""Check that layers taken straight from the builder's store are right, and that every failure ends in BuildKit's export.

Usage: python3 runtime/heavy/test_direct.py [--no-vm]. It needs no registry access.
"""
import gzip
import hashlib
import json
import os
from pathlib import Path
import random
import resource
import signal
import socket
import struct
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
import archive
import direct
import shared

root = Path(__file__).resolve().parents[2]
OCI = "application/vnd.oci.image.layer.v1.tar"
WORDS = [f"word{i}" for i in range(5000)]


def passed(name):
    print(f"PASS {name}", flush=True)


class Store:
    """A builder's folder with a layer port that answers as told: whole, cut, damaged, missing or silent."""

    def __init__(self, folder):
        self.folder, self.blobs, self.faults, self.asked = folder, {}, {}, []
        self.server = socket.socket(socket.AF_UNIX)
        self.server.bind(str(folder / "layers.sock"))
        self.server.listen(16)
        threading.Thread(target=self.serve, daemon=True).start()

    def put(self, data, media=None):
        self.blobs[archive.digest(data)[7:]] = data
        return {"mediaType": media, "digest": archive.digest(data), "size": len(data)}

    def serve(self):
        while True:
            client, _ = self.server.accept()
            threading.Thread(target=self.answer, args=(client,), daemon=True).start()

    def answer(self, client):
        with client:
            name = client.recv(65).decode().strip()
            self.asked.append(name)
            data, fault = self.blobs[name], self.faults.get(name)
            if fault == "missing":
                client.sendall(struct.pack(">q", -1))
            elif fault == "silent":
                client.sendall(struct.pack(">q", len(data)) + data[:len(data) // 2])
                client.recv(1)
            elif fault == "mute":
                client.recv(1)
            elif fault != "gone":
                half = len(data) // 2
                body = data[:half] if fault == "cut" else data[:half] + bytes([data[half] ^ 1]) + data[half + 1:] if fault == "damaged" else data
                try:
                    client.sendall(struct.pack(">q", len(data)) + body)
                except OSError:
                    pass


def offline():
    with tempfile.TemporaryDirectory(dir="/tmp") as tmp:
        tmp = Path(tmp)
        (tmp / "builder").mkdir()
        store = Store(tmp / "builder")
        text = " ".join(random.Random(1).choices(WORDS, k=2_000_000)).encode()
        plain, small, packed = store.put(text, OCI), store.put(b"small", OCI), store.put(gzip.compress(text[:3 << 20]), OCI + "+gzip")
        config = store.put(b'{"rootfs":{}}', "application/vnd.oci.image.config.v1+json")
        manifest = store.put(json.dumps({"schemaVersion": 2, "config": config, "layers": [packed, plain, small]}).encode(),
                             "application/vnd.oci.image.manifest.v1+json")
        answer = tmp / "answer.json"
        answer.write_text(json.dumps({"containerimage.descriptor": dict(manifest, annotations={"config.digest": config["digest"]})}))

        def attempt(cache, builder=store.folder):
            with archive.Layers(tmp / cache) as layers:
                began = time.monotonic()
                done = direct.fetch(layers, builder, answer, 6)
                took = time.monotonic() - began
                assert not list(layers.gzip.glob("new-*")), "an unfinished file stayed"
                for path in (layers.blobs / "sha256").iterdir():
                    assert hashlib.sha256(path.read_bytes()).hexdigest() == path.name, "a wrong file was kept"
                for path in layers.gzip.iterdir():
                    assert hashlib.sha256(path.read_bytes()).hexdigest() == path.name.rpartition("-")[2], "a wrong gzip file was kept"
                try:
                    os.waitpid(-1, os.WNOHANG)
                    raise SystemExit("FAIL a receiving process stayed")
                except ChildProcessError:
                    pass
                return done, took, archive.write(layers, "a:1", 6).read_bytes() if done else None

        done, _, first = attempt("good")
        assert done and len(store.asked) == 5
        done, _, second = attempt("good")
        assert done and len(store.asked) == 5, "a kept layer was sent again"
        # The same image through the files that BuildKit's export leaves.
        with archive.Layers(tmp / "export") as layers:
            for name, data in store.blobs.items():
                layers.path("sha256:" + name).write_bytes(data)
            (layers.export / "index.json").write_text(json.dumps({"manifests": [manifest]}))
            other = archive.write(layers, "a:1", 6)
            (tmp / "good.tar").write_bytes(first)
            with tarfile.open(tmp / "good.tar") as a, tarfile.open(other) as b:
                files = [{m.name: t.extractfile(m).read() for m in t if m.isfile()} for t in (a, b)]
            assert files[0].pop("index.json") != files[1].pop("index.json") and files[0] == files[1]
        passed("a good answer gives the same files as the export, and kept layers are not asked for")

        direct.SILENCE = 1
        for fault, limit in (("missing", 1), ("gone", 1), ("cut", 3), ("damaged", 3), ("silent", 4), ("mute", 2)):
            for blob in (manifest, config, packed, plain):
                store.faults = {blob["digest"][7:]: fault}
                done, took, _ = attempt(f"{fault}-{blob['digest'][7:15]}")
                assert not done and took < limit, (fault, done, took)
        store.faults = {}
        passed("a missing, cut, damaged or silent answer ends the attempt in time and leaves nothing wrong")

        (tmp / "none").mkdir()
        (tmp / "stale").mkdir()
        with socket.socket(socket.AF_UNIX) as dead:
            dead.bind(str(tmp / "stale/layers.sock"))
        assert not attempt("none-cache", tmp / "none")[0] and not attempt("stale-cache", tmp / "stale")[0]
        good = answer.read_text()
        for bad in ("", "{}", "[]", '{"containerimage.descriptor":{"digest":"sha256:../../x"}}'):
            answer.write_text(bad)
            assert not attempt("answers")[0]
        answer.write_text(good)
        passed("a builder without the port and an unusable answer from the client are no failure")

        limits = resource.getrlimit(resource.RLIMIT_FSIZE)
        resource.setrlimit(resource.RLIMIT_FSIZE, (4 << 20, limits[1]))
        try:
            assert not attempt("full")[0]
        finally:
            resource.setrlimit(resource.RLIMIT_FSIZE, limits)
        assert attempt("full")[0]
        passed("a file that cannot be written ends the attempt")


def online():
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp).resolve()
        (tmp / "tmp").mkdir()
        cache = tmp / "cache"
        env = {k: v for k, v in os.environ.items() if not k.startswith("BS_") or k == "BS_NET_DIR"}
        env.update(BS_CACHE_DIR=str(cache), BS_BUILDER_IDLE_SECONDS="60", TMPDIR=str(tmp / "tmp"), PATH=f"{root / 'runtime'}:{env['PATH']}")
        numbers = iter(range(1000))
        source = random.Random(3)
        big = " ".join(source.choices(WORDS, k=1_500_000)).encode()  # About 13 MB.

        def project(name, copies=20):
            folder = tmp / name
            (folder / "big").mkdir(parents=True, exist_ok=True)
            for i in range(copies):
                (folder / f"big/{i}").write_bytes(big)
            (folder / "big/note").write_text(name + str(next(numbers)))
            (folder / "Dockerfile").write_text("FROM scratch\nCOPY big /big\nCOPY Dockerfile /last\n")
            return folder

        def begin(folder):
            output = tmp / f"{next(numbers)}.tar"
            process = subprocess.Popen(["bloodstack-vm", "build", folder, "--output", output], env=env, stdout=subprocess.PIPE,
                                       stderr=subprocess.STDOUT, text=True, start_new_session=True)
            process.output, process.folder = output, folder
            return process

        def end(process, export=False):
            text, _ = process.communicate(timeout=120)
            if process.returncode:
                sys.exit(f"FAIL {text[-3000:]}")
            assert ("Using BuildKit's export" in text) == export, text[-1500:]
            with tarfile.open(process.output) as file:
                files = {m.name: file.extractfile(m).read() for m in file if m.isfile()}
            for name, data in files.items():
                assert not name.startswith("blobs/") or hashlib.sha256(data).hexdigest() == name.rpartition("/")[2]
            entry, = json.loads(files["manifest.json"])
            assert (process.folder / "big/note").read_bytes() in gzip.decompress(files[entry["Layers"][0]])
            return files

        def during(process):
            """Return once a layer is on its way to the Mac."""
            while process.poll() is None:
                for path in cache.glob("layers/build-*/" + "?" * 64):
                    try:
                        if path.stat().st_size > 1 << 20:
                            return path
                    except FileNotFoundError:
                        pass
                time.sleep(0.001)
            raise SystemExit("FAIL no layer was seen arriving\n" + process.stdout.read()[-2000:])

        def calm():
            """No process of a build is left. Unfinished files go with the next build."""
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                text = subprocess.check_output(["ps", "-axo", "command="], text=True)
                if not [l for l in text.splitlines() if str(tmp) in l and ("run.py" in l or "docker-buildx" in l)]:
                    return
                time.sleep(0.05)
            raise SystemExit("FAIL a process of a stopped build is still there")

        try:
            one = project("one")
            files = end(begin(one))
            # The same build without the port must give the same archive.
            (cache / "layers.sock").rename(cache / "away.sock")
            for path in cache.glob("layers/*/**/*"):
                if path.is_file():
                    path.unlink()
            other = end(begin(one), export=True)
            (cache / "away.sock").rename(cache / "layers.sock")
            times = []
            for each in (files, other):
                index = json.loads(each["index.json"])
                times.append(index["manifests"][0]["annotations"].pop("org.opencontainers.image.created"))
                each["index.json"] = json.dumps(index)
            assert list(files) == list(other) and files == other and all(len(t) == 20 for t in times), times
            passed("a first build takes its layers directly, and without the port the archive is the same")

            for count in (2, 4):
                group = [begin(project(f"many{count}-{i // 2 if count == 4 else i}" if i else f"many{count}")) for i in range(count)]
                for process in group:
                    end(process)
            passed("two and four builds at once take their own large layers directly")

            for number in (signal.SIGTERM, signal.SIGINT, signal.SIGKILL):
                process = begin(project("stopped"))
                during(process)
                os.kill(process.pid, number)
                process.communicate(timeout=30)
                assert process.returncode and not process.output.exists()
                calm()
                end(begin(project("stopped")))
            assert not [p for p in cache.glob("layers/build-*")] and not list(cache.glob("layers/gzip/new-*"))
            passed("a build stopped during a copy leaves no process, file or name, and the next one works")

            process = begin(project("client", 40))
            while subprocess.run(["pkill", "-9", "-f", f"docker-buildx.*{process.folder}$"]).returncode:
                assert process.poll() is None
            text, _ = process.communicate(timeout=30)
            assert process.returncode and not process.output.exists()
            end(begin(project("client")))
            passed("a killed client fails its own build only")

            process = begin(project("builder"))
            during(process)
            os.kill(int((cache / "lock").read_text()), signal.SIGKILL)
            end(process, export=True)
            passed("a build whose builder dies during a copy finishes with a new builder")

            state = tmp / "prune"
            (state / "instances").mkdir(parents=True)
            (state / "instances/bloodstack").write_text(json.dumps({"Name": "bloodstack", "Driver": "remote", "Nodes": [
                {"Name": "bloodstack0", "Endpoint": f"unix://{shared.short_link(cache)}/buildkit.sock"}]}))
            command = [shared.client_program(), "prune", "--all", "--force", "--builder", "bloodstack"]
            for i in range(3):
                process = begin(project("pruned"))
                if i:
                    during(process)
                while process.poll() is None:
                    subprocess.run(command, env=dict(env, BUILDX_CONFIG=str(state), DOCKER_CONFIG=str(state)), capture_output=True)
                text = process.stdout.read()
                assert not process.returncode, text[-2000:]
            end(begin(project("pruned")))
            passed("builds finish while the cache is pruned all the time")
        finally:
            subprocess.run([sys.executable, root / "runtime/heavy/shared.py", "stop"], env=env)


offline()
if "--no-vm" not in sys.argv:
    online()
