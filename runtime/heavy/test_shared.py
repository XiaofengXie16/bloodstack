"""Check that simultaneous builds share one VM without disturbing each other. Needs no registry."""
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tarfile
import tempfile
import time

here = Path(__file__).resolve().parent
sys.path.insert(0, str(here))
import shared

launcher = here.parent / "bloodstack-vm"
tmp = Path(tempfile.mkdtemp(prefix="bs-shared-test-"))
# Longer than a Unix socket path may be.
cache = tmp / ("cache-" + "x" * 90)
env = dict(os.environ, BS_CACHE_DIR=str(cache), BS_BUILDER_IDLE_SECONDS="60", TMPDIR=str(tmp / "tmp"))
for name in ("BS_COLD", "BS_PACK_CONTEXT", "BS_PROFILE_BUILD", "BS_PREFETCH"):
    env.pop(name, None)
(tmp / "tmp").mkdir()
BASE = '''FROM scratch
COPY root/ /
ENV PATH=/bin
RUN ["/bin/busybox", "--install", "-s", "/bin"]
'''


def machines():
    text = subprocess.check_output(["ps", "-axo", "pid=,comm="], text=True)
    return {int(l.split()[0]) for l in text.splitlines() if l.endswith("com.apple.Virtualization.VirtualMachine")}


def project(name, steps, files={}):
    folder = tmp / name
    (folder / "root").mkdir(parents=True, exist_ok=True)
    if not (folder / "root/bin").exists():
        with open(shared.binaries / "heavy/builder.cpio", "rb") as archive:
            subprocess.run(["cpio", "-idm", "bin/busybox", "lib/ld-musl-*"], stdin=archive, cwd=folder / "root", stderr=subprocess.DEVNULL)
    (folder / "Dockerfile").write_text(BASE + steps)
    for path, text in files.items():
        (folder / path).write_text(text)
    return folder


count = 0


def begin(folder, *options, **settings):
    global count
    count += 1
    output = tmp / f"out-{count}.tar"
    process = subprocess.Popen(["sh", launcher, "build", folder, "--output", output, *options], env=dict(env, **settings),
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    process.output = output
    return process


def end(process, code=0, timeout=90):
    text, _ = process.communicate(timeout=timeout)
    if process.returncode != code:
        raise SystemExit(f"FAIL expected exit {code}, got {process.returncode}\n{text[-3000:]}\n{(cache / 'builder.log').read_text(errors='replace')[-2000:]}")
    assert process.output.exists() == (code == 0), "output file"
    return text


def layers(path):
    """Content of every layer: path, mode, link and checksum of each file, without timestamps."""
    result = []
    with tarfile.open(path) as archive:
        manifest, = json.load(archive.extractfile("manifest.json"))
        for name in manifest["Layers"]:
            with tarfile.open(fileobj=archive.extractfile(name)) as layer:
                result.append([(m.name, m.mode, m.linkname, hashlib.sha256(layer.extractfile(m).read()).hexdigest() if m.isreg() else "") for m in layer])
    return result


def content(path):
    """Image ID, tag and the complete content of every layer, checked against the digests in the image."""
    with tarfile.open(path) as archive:
        entry, = json.load(archive.extractfile("manifest.json"))
        text = archive.extractfile(entry["Config"]).read()
        assert entry["Config"].endswith(hashlib.sha256(text).hexdigest())
        result = []
        for name in entry["Layers"]:
            data = archive.extractfile(name).read()
            assert name.endswith(hashlib.sha256(data).hexdigest())
            result.append(gzip.decompress(data) if data[:2] == b"\x1f\x8b" else data)
        config = json.loads(text)
        assert ["sha256:" + hashlib.sha256(d).hexdigest() for d in result] == config["rootfs"]["diff_ids"]
        return entry["Config"], entry["RepoTags"], config, result


def reference(folder, tag="bloodstack:local"):
    """The archive that BuildKit itself writes for the same cached build, with every layer compressed by it."""
    target = tmp / "reference.tar"
    state = tmp / "reference-client"
    (state / "instances").mkdir(parents=True, exist_ok=True)
    (state / "instances/bloodstack").write_text(json.dumps({"Name": "bloodstack", "Driver": "remote", "Nodes": [
        {"Name": "bloodstack0", "Endpoint": f"unix://{shared.short_link(cache.resolve())}/buildkit.sock"}]}))
    subprocess.run([shared.client_program(), "build", "--builder", "bloodstack", "--output",
                    f"type=docker,name={tag},dest={target},compression=gzip,force-compression=true", folder], check=True, stderr=subprocess.DEVNULL,
                   env=dict(os.environ, BUILDX_CONFIG=str(state), DOCKER_CONFIG=str(state), BUILDX_NO_DEFAULT_ATTESTATIONS="1", BUILDX_GIT_INFO="false"))
    return target


def read(path, wanted):
    found = None
    with tarfile.open(path) as archive:
        manifest, = json.load(archive.extractfile("manifest.json"))
        for name in manifest["Layers"]:
            with tarfile.open(fileobj=archive.extractfile(name)) as layer:
                if wanted in layer.getnames():
                    found = layer.extractfile(wanted).read().decode()
    return found


def pid():
    return int((cache / "lock").read_text())


def wait(process, text):
    """Read a build's log until it contains text, and return what was read."""
    seen = ""
    for line in process.stdout:
        seen += line
        if text in line:
            return seen
    raise SystemExit("FAIL build ended early\n" + seen[-3000:])


def passed(name):
    print(f"PASS {name}", flush=True)


before = machines()
try:
    # One VM, one store.
    one = project("one", "COPY note /note\n", {"note": "hello"})
    first = begin(one)
    end(first)
    owner = pid()
    second = begin(one)
    assert "CACHED" in end(second) and pid() == owner and len(machines() - before) == 1
    assert layers(first.output) == layers(second.output)
    passed("a second build reuses the VM and the store")

    # Eight at once: one shared slow step, one private step, private logs, right contents.
    slow = "RUN cat /proc/sys/kernel/random/uuid >/shared; sleep 2\n"
    noisy = "COPY note /note\nRUN for i in $(seq 200); do echo \"token-$(cat /note)-$i\"; done; md5sum /note >/sum\n"
    folders = [project(f"many{i}", slow + noisy, {"note": f"build{i}"}) for i in range(8)]
    group = [begin(f) for f in folders]
    logs = [end(p) for p in group]
    assert len({read(p.output, "shared") for p in group}) == 1, "the identical step ran more than once"
    for i, (process, log) in enumerate(zip(group, logs)):
        assert read(process.output, "note") == f"build{i}"
        assert set(re.findall(r"token-(build\d)-", log)) == {f"build{i}"}, "mixed logs"
        assert log.count("BS_BUILD_BEGIN") == 1 and log.count("BS_HEAVY_EXIT=0") == 1
    assert pid() == owner and len(machines() - before) == 1
    passed("eight builds share one VM and one run of an identical step, with separate logs")
    for folder, process in zip(folders, group):
        again = begin(folder)
        end(again)
        assert layers(again.output) == layers(process.output)
        cold = begin(folder, "--cold") if folder is folders[0] else None
        if cold:
            text = end(cold)
            assert "CACHED" not in text
            a, b = layers(cold.output), layers(process.output)
            assert len(a) == len(b) and a[3:] == b[3:] and a[:2] == b[:2], "cold build differs"
    assert pid() == owner
    passed("simultaneous, single and --cold builds have equal contents")

    # Only a new layer leaves the builder, and archives of the same build are identical.
    kept = cache / "layers/blobs/sha256"
    grown = project("grown", "COPY large /large\nCOPY note /note\n", {"large": "0123456789abcdef" * 500_000, "note": "1"})
    end(begin(grown))
    before_edit = {p.name: p.stat().st_ino for p in kept.iterdir()}
    (grown / "note").write_text("2")
    process, twin = begin(grown), begin(grown)
    end(process)
    end(twin)
    new = [p for p in kept.iterdir() if p.name not in before_edit]
    assert sum(p.stat().st_size for p in new) < 100_000 and all((kept / n).stat().st_ino == i for n, i in before_edit.items())
    assert layers(process.output) == layers(twin.output) and read(process.output, "note") == "2"
    # The folder may be deleted at any time.
    subprocess.run(["rm", "-rf", cache / "layers"], check=True)
    again = begin(grown)
    end(again)
    assert layers(again.output) == layers(process.output)
    assert not list((cache / "layers").glob("build-*")), "unfinished files"
    passed("only new layers leave the builder, and equal builds give equal images")

    # Everything an image can hold, compared with the archive that BuildKit writes for the same build.
    varied = project("varied", """COPY note /note
RUN mkdir -p /d/sub /gone && echo 1 >/d/a && ln /d/a /d/hard && ln -s a /d/soft && ln -s /missing /d/broken && echo x >/gone/x && echo y >/d/sub/y && chmod 4755 /d/a && chown 1234:5678 /d/sub/y && mkfifo /d/pipe && mknod /d/device c 1 3
RUN ["/bin/mark", "/d/a", "user.test", "/note", "security.capability"]
RUN rm -rf /gone /d/hard && rm -rf /d/sub && mkdir /d/sub && echo z >/d/sub/z && touch "/d/a name with spaces and ünïcode" "/d/$(printf 'n%.0s' $(seq 200))"
RUN true
ENV KEY=value
WORKDIR /made/by/workdir
RUN head -c 300000000 /dev/zero >/zeros && head -c 40000000 /dev/urandom >/noise
FROM scratch AS other
COPY note /from-other
FROM base AS last
COPY --from=other /from-other /copied
COPY --link note /linked
LABEL a=b
""", {"note": "all"})
    recipe = (varied / "Dockerfile").read_text().replace("FROM scratch\n", "FROM scratch AS base\n", 1)
    (varied / "Dockerfile").write_text(recipe)
    (tmp / "mark.go").write_text("""package main
import ("os"; "syscall")
func main() {
    capability := []byte{1, 0, 0, 2, 0, 4, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0}
    for i := 1; i < len(os.Args); i += 2 {
        value := []byte("marked")
        if os.Args[i+1] == "security.capability" { value = capability }
        if err := syscall.Setxattr(os.Args[i], os.Args[i+1], value, 0); err != nil { panic(err) }
    }
}
""")
    subprocess.run(["go", "build", "-o", varied / "root/bin/mark", tmp / "mark.go"], check=True, env=dict(os.environ, CGO_ENABLED="0", GOOS="linux", GOARCH="arm64", GO111MODULE="off"))
    process = begin(varied)
    end(process)
    ours, theirs = content(process.output), content(reference(varied))
    assert ours == theirs, "the archive differs from BuildKit's"
    seen = {}
    for data in ours[3]:
        with tarfile.open(fileobj=io.BytesIO(data)) as layer:
            seen.update({m.name: m for m in layer})
    assert "copied" in seen and "linked" in seen
    print(f"     {len(ours[3])} layers, {len(seen)} names, {sum(map(len, ours[3])) >> 20} MiB equal")
    # The first stage holds the difficult files, so build it as an image of its own.
    (varied / "Dockerfile").write_text(recipe[:recipe.index("FROM scratch AS other")])
    process = begin(varied, "--tag", "localhost:5000/team/app:v1")
    end(process)
    ours = content(process.output)
    assert ours == content(reference(varied, "localhost:5000/team/app:v1")) and ours[1] == ["localhost:5000/team/app:v1"]
    seen, removed = {}, set()
    for data in ours[3]:
        with tarfile.open(fileobj=io.BytesIO(data)) as layer:
            for m in layer:
                seen[m.name.rstrip("/")] = m
                removed |= {m.name} if ".wh." in m.name else set()
    assert any("d/.wh.hard" in n for n in removed) and any(".wh.gone" in n for n in removed), removed
    assert any("SCHILY.xattr." in k for m in seen.values() for k in m.pax_headers), "no extended attributes"
    assert seen["d/soft"].issym() and seen["d/pipe"].isfifo() and seen["d/device"].ischr() and seen["zeros"].size == 300_000_000
    passed("archives equal BuildKit's: stages, removed files, links, attributes, devices, large and empty layers")

    # Two folders with the same last name, and files with equal path, size and time but other contents. Kept
    # layers are found by digest only, so each archive holds exactly the image that BuildKit made in that build.
    pair = [project(f"{side}/app", "COPY note /note\n", {"note": f"folder {side}"}) for side in "ab"]
    for folder in pair:
        os.utime(folder / "note", (1700000000, 1700000000))
    for group in ([pair[0]], [pair[1]], pair, pair[::-1]):
        for folder, process in [(f, begin(f)) for f in group]:
            reported, = re.findall(r"exporting config sha256:(\w+) .*done", end(process))
            assert content(process.output)[0].endswith(reported), folder
    passed("two projects with the same folder name get exactly the image that BuildKit reported for each")

    # A damaged or missing kept layer is sent or compressed again.
    for victim in ("blobs/sha256", "gzip"):
        largest = max((cache / "layers" / victim).iterdir(), key=lambda p: p.stat().st_size)
        for damage in ("flip", "cut", "delete"):
            if victim == "blobs/sha256":
                for path in (cache / "layers/gzip").iterdir():
                    path.unlink()
            largest.chmod(0o600)
            if damage == "flip":
                with largest.open("r+b") as file:
                    file.seek(1000)
                    file.write(b"damaged")
            elif damage == "cut":
                os.truncate(largest, 1000)
            else:
                largest.unlink()
            again = begin(varied, "--tag", "localhost:5000/team/app:v1")
            text = end(again)
            assert content(again.output) == ours
            assert ("Exporting again" in text) == (damage != "delete"), text
            again.output.unlink()
    assert sorted(p.stat().st_size for p in (cache / "layers/gzip").iterdir()), "nothing kept"
    passed("damaged and missing kept layers are replaced and never shipped")

    # Files that look equal in two projects must not be exchanged.
    twins = [project(f"twin{i}", "COPY note /note\n", {"note": f"twin{i}"}) for i in range(4)]
    for folder in twins:
        os.utime(folder / "note", (1700000000, 1700000000))
    for folder in twins:
        process = begin(folder)
        end(process)
        assert read(process.output, "note") == folder.name
    group = [begin(f) for f in twins]
    for folder, process in zip(twins, group):
        end(process)
        assert read(process.output, "note") == folder.name
    passed("equal names, sizes and times in two projects are not confused")

    # RUN steps have their own localhost and cannot reach each other.
    server = project("server", """RUN --mount=type=cache,id=meet,target=/meet ip -4 addr show eth0 | awk '/inet/ {sub("/.*","",$2); print $2}' >/meet/address; \\
  (echo secret | timeout 12 nc -l -p 3000 >/dev/null || true) & sleep 1; echo SERVING; sleep 6; netstat -ltn | grep -q :3000
""")
    client = project("client", '''RUN --mount=type=cache,id=meet,target=/meet test -s /meet/address; echo "peer $(cat /meet/address)"; \\
  if timeout 3 nc "$(cat /meet/address)" 3000 </dev/null | grep secret; then exit 1; fi; \\
  (echo own | timeout 8 nc -l -p 3000 >/dev/null) & sleep 1; timeout 2 nc 127.0.0.1 3000 </dev/null | grep own
''')
    a = begin(server)
    wait(a, "SERVING")
    end(begin(client))
    end(a)
    passed("RUN steps can use the same port and cannot reach each other")

    # Failure, Ctrl-C and SIGKILL of one build leave the others alone.
    steady = project("steady", f"RUN echo {time.time()}; echo STARTED; sleep 6; echo done >/done\n")
    failing = project("failing", "RUN echo about-to-fail; exit 7\n")
    a, twin = begin(steady), begin(steady)
    wait(a, "STARTED")
    assert "about-to-fail" in end(begin(failing), 1)
    os.killpg(twin.pid, signal.SIGINT)
    twin.communicate(timeout=20)
    assert twin.returncode not in (0, None) and not twin.output.exists()
    victim = begin(project("victim", f"RUN echo {time.time()}; echo VICTIM; sleep 100\n"))
    wait(victim, "VICTIM")
    os.killpg(victim.pid, signal.SIGKILL)
    victim.wait()
    end(a)
    assert read(a.output, "done") == "done\n" and pid() == owner
    passed("a failure, a Ctrl-C and a killed client do not disturb other builds")
    quick = time.monotonic()
    term = begin(project("term", f"RUN echo {time.time()}; echo TERM; sleep 100\n"))
    wait(term, "TERM")
    term.terminate()
    os.killpg(term.pid, signal.SIGTERM)
    term.communicate(timeout=20)
    assert time.monotonic() - quick < 20 and term.returncode not in (0, None)
    passed("SIGTERM cancels a build")
    orphan = begin(project("orphan", f"RUN echo {time.time()}; echo ORPHAN; sleep 100\n"))
    wait(orphan, "ORPHAN")
    launchers = subprocess.check_output(["pgrep", "-g", str(orphan.pid), "-f", "run.py"], text=True).split()
    os.kill(int(launchers[0]), signal.SIGKILL)
    orphan.communicate(timeout=20)
    assert subprocess.run(["pgrep", "-g", str(orphan.pid)], stdout=subprocess.DEVNULL).returncode, "client still runs"
    passed("a build ends when only its launcher is killed")

    # A repeated build must notice every change that BuildKit's rules notice.
    tree = project("tree", "COPY files/ /files/\n")
    files = tree / "files"
    files.mkdir()
    for name in ("same", "gone", "old", "mode"):
        (files / name).write_text("1")
        os.utime(files / name, (1700000000, 1700000000))
    (files / "link").symlink_to("same")
    end(begin(tree))
    (files / "same").write_text("2")  # Same size, new time.
    (files / "gone").unlink()
    (files / "old").rename(files / "new")
    (files / "mode").chmod(0o755)
    (files / "link").unlink()
    (files / "link").symlink_to("mode")
    process, cold = begin(tree), begin(tree, "--cold")
    end(process)
    end(cold)
    changed = {m[0]: m for m in layers(process.output)[-1]}
    assert read(process.output, "files/same") == "2" and changed["files/mode"][1] == 0o755 and changed["files/link"][2] == "mode"
    assert "files/gone" not in changed and "files/old" not in changed and "files/new" in changed
    assert layers(process.output)[-1] == layers(cold.output)[-1]
    passed("edited, deleted, renamed, relinked and permission-changed files are noticed")

    # Many builds.
    group = [begin(folders[i % 8]) for i in range(20)]
    for i, process in enumerate(group):
        end(process)
        assert read(process.output, "note") == f"build{i % 8}"
    passed("twenty builds at once")

    # A build that eats all memory.
    a = begin(project("steady", f"RUN echo {time.time()}; echo STARTED; sleep 8; echo done >/done\n"), BS_MEMORY_MIB="2048")
    wait(a, "STARTED")
    owner = pid()
    hog = begin(project("hog", f"RUN echo {time.time()}; tail /dev/zero\n"), BS_MEMORY_MIB="2048")
    end(hog, 1)
    end(a)
    assert pid() == owner
    passed("a build that runs out of memory fails alone, and new VM settings restart an idle builder")

    # Kill the VM and the host process in the middle of a build that has just stored a layer.
    for round, target in enumerate(["vm", "host", "vm", "host"]):
        big = project("big", f"RUN echo {round}; for i in $(seq 200); do head -c 200000 /dev/urandom >/f$i; done; cat /f* | sha256sum >/check\nCOPY note /note\nRUN echo {round} STORED; sleep 100\n", {"note": str(round)})
        process = begin(big)
        wait(process, f"{round} STORED")
        if target == "vm":
            vm, = machines() - before
            os.kill(vm, signal.SIGKILL)
        else:
            os.kill(pid(), signal.SIGKILL)
        killed = time.monotonic()
        text, _ = process.communicate(timeout=30)
        assert process.returncode == 1 and not process.output.exists() and "The builder stopped" in text, text
        assert time.monotonic() - killed < 10
        project("big", (big / "Dockerfile").read_text()[len(BASE):].replace("sleep 100", "cat /f* | sha256sum | cmp - /check"))
        process = begin(big)
        text = end(process)
        print(f"     after killing the {target}: {text.count('CACHED')} cached steps, contents verified")
    passed("killing the VM fails its builds at once, and the next build works from an intact store")

    # A build in its own VM finds uncompressed layers in the store, and must still write a compressed archive.
    process = begin(varied)
    end(process)
    shared.stop(cache)
    for level in ({}, {"BS_GZIP_LEVEL": "1"}):
        private = begin(varied, BS_PROFILE_BUILD="1", **level)
        text = end(private)
        assert "CACHED" in text and "Building cold" not in text
        assert content(private.output) == content(process.output)
        assert private.output.stat().st_size < process.output.stat().st_size * 1.2, "not compressed"
    passed("a build in its own VM writes the same image, compressed, from the same store")

    # Idle shutdown.
    end(begin(one), 0)
    shared.stop(cache)
    end(begin(one, BS_BUILDER_IDLE_SECONDS="2"))
    owner = pid()
    time.sleep(6)
    assert not (cache / "builder.sock").exists() and not machines() - before
    assert subprocess.run(["ps", "-p", str(owner)], stdout=subprocess.DEVNULL).returncode
    # Keep arriving exactly when it stops.
    for i in range(6):
        end(begin(one, BS_BUILDER_IDLE_SECONDS="0"))
    passed("an idle builder stops and later builds start another")
    end(begin(one))
finally:
    if cache.exists():
        shared.stop(cache)
    time.sleep(0.5)
    left = sorted(p.name for p in (tmp / "tmp").iterdir())
    extra = machines() - before
    subprocess.run(["rm", "-rf", tmp])
# The two launchers that got SIGKILL could not remove their own folders.
assert len(left) <= 2 and not extra, (left, extra)
passed("no VM, process or temporary file is left")
