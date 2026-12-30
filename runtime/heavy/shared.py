"""Join the shared builder VM, or start it when no build is using one."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time

here = Path(__file__).resolve().parent
binaries = here.parent / "build"
STORE_GIB = 96  # Sparse. BuildKit collects garbage well below this.


def cache_folder():
    folder = Path(os.getenv("BS_CACHE_DIR", Path.home() / "Library/Caches/bloodstack/buildkit"))
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    return folder.resolve()


def lock_store(folder):
    """Take the store for one VM and return the lock and disk, or None while another VM has it."""
    # Virtualization.framework locks the disk image itself, so use a separate lock file.
    lock = os.open(folder / "lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(lock)
        return None
    os.ftruncate(lock, 0)  # Only a shared builder writes its pid here.
    disk = os.open(folder / "store.raw", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    if not os.fstat(disk).st_size:
        os.ftruncate(disk, STORE_GIB << 30)
    os.close(disk)
    return lock, folder / "store.raw"


def append_files(ramdisk, folder, names):
    with ramdisk.open("ab") as out:
        out.write(bytes(-out.tell() % 4))
        subprocess.run(["cpio", "-o", "-H", "newc"], input="\n".join(names).encode() + b"\n", cwd=folder,
                       stdout=out, stderr=subprocess.DEVNULL, check=True)


def clone(source, target):
    # APFS clones share blocks until modified, so a large ramdisk costs almost nothing.
    if subprocess.run(["/bin/cp", "-c", source, target], stderr=subprocess.DEVNULL).returncode:
        shutil.copyfile(source, target)


def client_program():
    """Find Docker's build client. It runs on the Mac, so it reads the project without crossing into the VM."""
    folders = [Path.home() / ".docker/cli-plugins", *map(Path, ("/usr/local/lib/docker/cli-plugins", "/opt/homebrew/lib/docker/cli-plugins"))]
    for path in [folder / "docker-buildx" for folder in folders] + [shutil.which("docker-buildx")]:
        if path and os.access(path, os.X_OK):
            return str(path)
    return None


def available():
    return (binaries / "builder").is_file() and (binaries / "agent").is_file() and client_program() is not None


def short_link(folder):
    """A short name for the cache folder, because a client needs the full socket path within 104 bytes."""
    private = os.confstr(65537)  # This user's own temporary folder on macOS.
    return Path(private) / ("bloodstack-" + hashlib.sha256(str(folder).encode()).hexdigest()[:16])


def settings(kernel, env, base):
    """Identify everything a running VM cannot change. A build with other settings needs another VM."""
    digest = hashlib.sha256()
    for path in (here / "builder-init", binaries / "agent", binaries / "builder"):
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    values = [str(kernel), kernel.stat().st_size, base.stat().st_size, env["BS_CPUS"], env["BS_MEMORY_MIB"],
              env.get("BS_KERNEL_ARGS"), os.getenv("BS_BUILDER_DNS", "tcp")]
    digest.update(json.dumps(values).encode())
    return digest.hexdigest()


def connect(folder):
    """Connect through a relative path, because a cache folder can exceed the socket path limit."""
    client = socket.socket(socket.AF_UNIX)
    back = os.open(".", os.O_RDONLY)
    try:
        os.chdir(folder)
        client.connect("builder.sock")
        return client
    except OSError:
        client.close()
        return None
    finally:
        os.fchdir(back)
        os.close(back)


def start(folder, kernel, env, base, config):
    """Start a builder VM that outlives this build. Return False if another kind of build has the store."""
    # Builds that start together queue here, and all but the first find a running builder.
    with open(folder / "starting", "w") as turn:
        fcntl.flock(turn, fcntl.LOCK_EX)
        deadline = time.monotonic() + 30
        while True:
            client = connect(folder)
            if client:
                client.close()
                return True
            held = lock_store(folder)
            if held:
                break
            # A builder that is shutting down releases the store soon. A private VM holds it for a whole build.
            if not (folder / "lock").stat().st_size or time.monotonic() > deadline:
                return False
            time.sleep(0.02)
        lock = held[0]
        files, process = Path(tempfile.mkdtemp(prefix="bloodstack-builder-")), None
        try:
            clone(base, files / "root.cpio")
            shutil.copy2(here / "builder-init", files / "init")
            (files / "suite").write_text("build")
            (files / "shared").mkdir()
            shutil.copy2(binaries / "agent", files / "shared/agent")
            (files / "shared/cached").touch()
            names = ["init", "suite", "shared", "shared/agent", "shared/cached"]
            if os.getenv("BS_BUILDER_DNS") == "udp":
                (files / "shared/udp").touch()
                names.append("shared/udp")
            append_files(files / "root.cpio", files, names)
            for name in reversed(names):
                (files / name).rmdir() if name == "shared" else (files / name).unlink()
            link = short_link(folder)
            link.unlink(missing_ok=True)
            link.symlink_to(folder)
            # Its own session and log, so it holds neither the terminal nor a pipe that a caller waits on.
            with open(folder / "builder.log", "wb") as log:
                process = subprocess.Popen(
                    [binaries / "builder", kernel, files / "root.cpio", files / "scratch.raw", folder, link],
                    env=dict(env, BS_BUILDER_CONFIG=config), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                    start_new_session=True, pass_fds=(lock,), cwd="/")
            os.pwrite(lock, str(process.pid).encode(), 0)
            while process.poll() is None:
                client = connect(folder)
                if client:
                    client.close()
                    return True
                time.sleep(0.005)
            raise SystemExit("The builder failed to start.\n" + (folder / "builder.log").read_text(errors="replace")[-1500:])
        except BaseException as error:
            if process and process.poll() is None:
                process.kill()
            shutil.rmtree(files, ignore_errors=True)
            if isinstance(error, OSError):
                raise SystemExit(f"Cannot start the builder: {error}")
            raise
        finally:
            os.close(lock)


def build(state, context, recipe, attributes, build_args, kernel, env, base, direct=None):
    """Return the log lines of one build in the shared VM, or None if the store is not available.

    The client keeps its files in state, a new folder that the caller removes. If the builder has a layer port,
    direct replaces the attributes and names a function. After a good build it gets the builder's folder and the
    client's answer, while the builder still cannot stop.
    """
    folder = cache_folder()
    config = settings(kernel, env, base)
    deadline = time.monotonic() + 60
    while True:
        session = connect(folder)
        if not session:
            if time.monotonic() > deadline or not start(folder, kernel, env, base, config):
                return None
            continue
        try:
            session.sendall(json.dumps({"config": config}).encode() + b"\n")
            accepted = session.recv(64)
        except OSError:
            accepted = b""
        if accepted:
            break
        session.close()  # This builder is shutting down. Nothing has started, so try again.
        time.sleep(0.02)
    if b"different" in accepted:
        print("Other builds are using the builder with different VM settings. Joining them.", flush=True)
    finished = None
    if direct and (folder / "layers.sock").exists():
        attributes, finished = direct
    return run_client(session, folder, state, context, recipe, attributes, build_args, finished)


def project_id(context):
    """Identify one real folder. BuildKit keeps a copy of each project and trusts equal sizes and times in it.

    A folder that was moved, or deleted and made again, is another project.
    """
    info = os.stat(context)
    return hashlib.sha256(f"{context}\0{info.st_ino}\0{info.st_birthtime}".encode(errors="surrogateescape")).hexdigest()[:32]


def run_client(session, folder, state, context, recipe, attributes, build_args, finished):
    # Keep the client away from the user's Docker settings and credentials.
    (state / "instances").mkdir(parents=True)
    (state / "instances/bloodstack").write_text(json.dumps({"Name": "bloodstack", "Driver": "remote", "Nodes": [
        {"Name": "bloodstack0", "Endpoint": f"unix://{short_link(folder)}/buildkit.sock", "Platforms": None,
         "DriverOpts": None, "Flags": None, "Files": None}], "Dynamic": False}))
    # The client tells BuildKit only the last part of a folder's path and this identity.
    (state / ".buildNodeID").write_text(project_id(context))
    # It names the Dockerfile's folder the same way. A new copy has a new time, so BuildKit always reads it.
    (state / "recipe").mkdir()
    for suffix in ("", ".dockerignore", ".rego"):
        source = recipe.with_name(recipe.name + suffix)
        if source.is_file():
            shutil.copyfile(source, state / "recipe" / source.name)
    recipe = state / "recipe" / recipe.name
    env = {k: v for k, v in os.environ.items() if not k.startswith(("BUILDX_", "BUILDKIT_", "DOCKER_", "OTEL_")) and k != "SOURCE_DATE_EPOCH"}
    env.update(BUILDX_CONFIG=str(state), DOCKER_CONFIG=str(state), BUILDX_NO_DEFAULT_ATTESTATIONS="1", BUILDX_GIT_INFO="false")
    command = [client_program(), "build", "--builder", "bloodstack", "--progress=plain", "--file", recipe, "--output", attributes]
    if finished:
        command += ["--metadata-file", state / "answer.json"]
        env["BUILDX_METADATA_PROVENANCE"] = "disabled"
    for arg in build_args:
        command += ["--build-arg", arg]

    def interrupted(*_):
        sys.exit(128 + signal.SIGTERM)
    previous = signal.signal(signal.SIGTERM, interrupted)
    client, status, lost = None, 1, False
    try:
        yield b"BS_BUILD_BEGIN"
        client = subprocess.Popen([*command, context], env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        session.sendall(b"%d\n" % client.pid)
        yield from client.stdout
        status = client.wait()
        if not status:
            if finished:
                finished(short_link(folder), state / "answer.json")
            yield b"BS_BUILD_END"
    except BrokenPipeError:
        pass
    finally:
        signal.signal(signal.SIGTERM, previous)
        if client and client.poll() is None:
            client.terminate()
            try:
                client.wait(5)
            except subprocess.TimeoutExpired:
                client.kill()
                client.wait()
        try:
            session.sendall(b"END\n")
            if status:  # A failed disk stops the builder. Let that happen before the next build looks for one.
                session.settimeout(10)
                lost = not session.recv(8)
        except OSError:
            lost = bool(status)
        session.close()
    if lost:
        yield f"The builder stopped during this build. See {folder / 'builder.log'}. The next build starts a new one.".encode()
    yield b"BS_HEAVY_EXIT=%d" % (1 if status else 0)


def stop(folder):
    """Stop the builder of this cache folder. Only a held lock proves that the pid is still ours."""
    path = folder / "lock"
    if not path.exists():
        return
    with open(path, "r+") as lock:
        for attempt in range(1500):
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return
            except BlockingIOError:
                lock.seek(0)
                pid = lock.read()
                if not pid:
                    raise SystemExit("A build with its own VM is using the cache")
                if not attempt:
                    os.kill(int(pid), signal.SIGTERM)
            time.sleep(0.02)
    raise SystemExit("The builder did not stop")


if __name__ == "__main__":
    if sys.argv[1:] != ["stop"]:
        raise SystemExit("Usage: shared.py stop")
    stop(cache_folder())
