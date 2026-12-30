"""Boot a disposable Linux Docker host in BloodStack for large application builds."""
import argparse
import contextlib
import errno
import os
import stat
import time
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from guest_kernel import host_resources, select
import archive
import direct
import shared

parser = argparse.ArgumentParser()
parser.add_argument("--suite", choices=["smoke", "all", "arm64", "amd64", "edx", "grafana", "build"], default="all")
parser.add_argument("context", nargs="?", type=Path)
parser.add_argument("-f", "--file", default="Dockerfile")
parser.add_argument("--build-arg", action="append", default=[])
parser.add_argument("--output", type=Path)
parser.add_argument("--cold", action="store_true", default=os.getenv("BS_COLD") == "1",
                    help="Start from an empty BuildKit store and discard it")
parser.add_argument("--tag", default="bloodstack:local")
args = parser.parse_args()
started = time.monotonic()
# Whole-VM profiles and speculative fetches need a VM of their own.
join = (args.suite == "build" and not args.cold and shared.available()
        and not any(os.getenv(name) == "1" for name in ("BS_PROFILE_BUILD", "BS_PREFETCH")))
if args.suite == "build":
    if not args.context or not args.context.is_dir() or not args.output:
        parser.error("Provide a context directory and --output PATH")
    context = args.context.resolve()
    recipe = (context / args.file).resolve()
    if not recipe.is_file() or context not in recipe.parents or Path(args.file).is_absolute():
        parser.error("Expected a Dockerfile inside the context")
    if os.path.lexists(args.output) or not args.output.parent.is_dir():
        parser.error("Choose a new output file in an existing directory")
    if any("=" not in item for item in args.build_arg):
        parser.error("--build-arg requires NAME=VALUE")
elif args.context or args.output:
    parser.error("Use --suite build with a context and output")


def pack_context(context, target):
    """Read every file here and fail if one cannot be read in full.

    The VM must not read the folder itself. macOS sometimes refuses it a file that has a hard link outside
    the folder, and BuildKit then puts an empty file in the image and reports success.
    """
    # The guest's tar reads long names only in the GNU format.
    with tarfile.open(target, "w", format=tarfile.GNU_FORMAT) as archive:
        archive.add(context, arcname=".")


def publish(ready):
    """Give a finished archive its name at once, and never replace a file."""
    ready.chmod(0o600)
    try:
        os.link(ready, args.output)
    except OSError as error:
        if error.errno != errno.EXDEV:
            raise
        with tempfile.TemporaryDirectory(dir=args.output.parent) as stage:
            near = Path(stage) / "image.tar"
            shutil.move(ready, near)
            os.link(near, args.output)
    print(f"Saved {args.output} in {time.monotonic() - started:.2f}s including boot and export", flush=True)


def open_cache():
    """Lock the persistent BuildKit disk. A build runs cold instead of waiting for another VM."""
    held = shared.lock_store(shared.cache_folder())
    if not held:
        print("Build cache is in use. Building cold.", flush=True)
    return held or (None, None)


here = Path(__file__).resolve().parent
build = here.parent / "build"
work = build / "heavy"
fixtures = Path.home() / "Library/Caches/bloodstack/sources"
kernel, guest_env = select(os.environ)
guest_env.pop("BS_CACHE_DISK", None)
builder = args.suite == "build"
base = work / ("builder.cpio" if builder else "base.cpio")
if not base.is_file():
    script = "prepare-builder.sh" if builder else "prepare.sh"
    parser.error(f"Run sh runtime/heavy/{script} first")
with tempfile.TemporaryDirectory(dir=None if builder else work) as tmp:
    folder = Path(tmp)
    if builder and context in folder.resolve().parents:
        parser.error("Choose a context that excludes the VM temporary directory")
    sources = folder / "sources"
    sources.mkdir()
    extra = []
    if args.suite == "build":
        output = folder / "export"
        output.mkdir()
        if "," in args.tag or not args.tag or any(c in args.tag for c in " \t"):
            parser.error("Expected a single image tag")
        options = ["--opt", "filename=" + args.file, "--output",
                   "type=docker,name=" + args.tag + ",dest=/export/image.tar"]
        level = os.getenv("BS_GZIP_LEVEL")
        if level is not None:
            if level not in "123456789" or len(level) != 1:
                parser.error("BS_GZIP_LEVEL must be an integer from 1 to 9")
            options[-1] += ",compression=gzip,compression-level=" + level
        if not args.cold:  # The shared builder leaves uncompressed layers in the store.
            options[-1] += ("" if level else ",compression=gzip") + ",force-compression=true"
        for arg in args.build_arg:
            options.extend(["--opt", "build-arg:" + arg])
        if any("\n" in arg or "\r" in arg for arg in options):
            parser.error("Multiline options are unsupported")
        (output / "options").write_text("\n".join(options) + "\n")
        (output / "project").write_text(shared.project_id(context))
        if os.getenv("BS_PROFILE_BUILD") == "1":
            (output / "profile").touch()
        dns = os.getenv("BS_BUILDER_DNS", "tcp")
        if dns not in ("tcp", "udp"):
            parser.error("BS_BUILDER_DNS must be tcp or udp")
        if dns == "udp":
            (output / "udp").touch()
        if (build / "agent").is_file():
            shutil.copy2(build / "agent", output / "agent")
        if os.getenv("BS_PREFETCH") == "1" and not args.build_arg:
            helper = build / "prefetch"
            if not helper.is_file():
                parser.error("Build runtime/build/prefetch first")
            # A planning failure must not invalidate a regular Dockerfile build.
            try:
                plan = subprocess.run([helper, recipe], stdout=subprocess.PIPE, timeout=5, check=True)
            except (OSError, subprocess.SubprocessError):
                print("Skipping unavailable speculative plan", flush=True)
            else:
                if plan.stdout:
                    (output / "fetch.llb").write_bytes(plan.stdout)
        extra = [output]
    elif args.suite == "grafana":
        shutil.copyfile(here / "grafana.sh", sources / "grafana.sh")
        subprocess.run(["tar", "-cf", sources / "grafana.tar", "grafana"],
                       cwd=fixtures, env=dict(os.environ, COPYFILE_DISABLE="1"), check=True)
    elif args.suite != "smoke":
        for name in ("devstack", "posthog"):
            shutil.copytree(fixtures / name, sources / name, symlinks=True)
    memory = {"smoke": "2048", "amd64": "8192", "grafana": "16384"}.get(args.suite, "12288")
    env = guest_env
    cpus = "8"
    if builder:
        cpus, memory = host_resources()
    env.setdefault("BS_CPUS", cpus)
    env.setdefault("BS_MEMORY_MIB", memory)
    print(f"Guest CPUs={env['BS_CPUS']} memoryMiB={env['BS_MEMORY_MIB']}", flush=True)

    def show(lines):
        """Print guest output and return whether the guest reported success."""
        ok = False
        for line in lines:
            print(line.decode(errors="replace").rstrip(), flush=True)
            if line.strip() in (b"BS_BUILD_BEGIN", b"BS_BUILD_END"):
                print(f"Elapsed {time.monotonic()-started:.2f}s", flush=True)
            if b"Kernel panic" in line:
                raise RuntimeError("Linux boot failed")
            if line.strip() == b"BS_HEAVY_EXIT=0":
                ok = True
        return ok

    def join_builder():
        """Build in the shared VM and write the archive. Return False if another kind of build has the store."""
        with archive.Layers(shared.cache_folder()) as layers:
            attributes = (f"type=oci,name={args.tag},tar=false,compression=uncompressed," +
                          '"dest=' + str(layers.export).replace('"', '""') + '"')
            level_now, arrived = int(level or 6), []
            # An image with its own time gets that time in BuildKit's export only.
            plain = "SOURCE_DATE_EPOCH" not in recipe.read_text(errors="replace") + " ".join(args.build_arg)
            for attempt in range(20):  # The first round takes layers directly. Each later one removes one damaged file.
                (layers.export / "index.json").unlink(missing_ok=True)  # The client would add to it.
                finished = None
                if plain and not attempt:
                    finished = lambda builder, answer: arrived.append(direct.fetch(layers, builder, answer, level_now))
                try:
                    joined = shared.build(folder / f"client-{attempt}", context, recipe, direct.OUTPUT if finished else attributes,
                                          args.build_arg, kernel, env, base, finished)
                except OSError as error:  # For example a full disk.
                    raise SystemExit(f"Cannot open the build cache: {error}")
                if not joined:
                    return False
                with contextlib.closing(joined):  # Leaving early cancels the build before its folder is removed.
                    if not show(joined):
                        raise SystemExit(1)
                if finished and not arrived[0]:
                    continue
                try:
                    ready = archive.write(layers, args.tag, level_now)
                    break
                except archive.Damaged as error:
                    # The damaged file is gone, so the builder sends that layer again. The build itself is cached.
                    print(f"{error}. Exporting again.", flush=True)
            else:
                raise SystemExit("Cannot save the image: files in the build cache keep changing")
            publish(ready)
            return True

    done = False
    if join:
        signal.signal(signal.SIGTERM, lambda *_: sys.exit(128 + signal.SIGTERM))  # Leave through the cleanup code.
        try:
            done = join_builder()
        except OSError as error:
            raise SystemExit(f"Cannot save the image: {error.strerror}: {error.filename2 or error.filename or args.output}")
    if not done:
        if builder:
            try:
                pack_context(context, sources / "context.tar")
            except (OSError, tarfile.TarError) as error:
                raise SystemExit(f"Cannot read the build context: {error}")
        lock = None
        if builder and not args.cold:
            lock, store = open_cache()
            if lock is not None:
                env["BS_CACHE_DISK"] = str(store)
                (output / "cached").touch()
        root = folder / "root.cpio"
        shared.clone(base, root)
        shutil.copy2(here / ("builder-init" if builder else "init"), folder / "init")
        (folder / "suite").write_text(args.suite)
        shared.append_files(root, folder, ["init", "suite"])
        with subprocess.Popen([build / "boot", kernel, root, "--heavy", sources, folder / "data.raw", *extra],
                              env=env, stdout=subprocess.PIPE) as vm:
            try:
                ok = show(vm.stdout)
                if vm.wait() or not ok:
                    raise SystemExit(1)
            finally:
                vm.kill()
                vm.wait()
                if lock is not None:
                    os.close(lock)
        if builder:
            artifact = output / "image.tar"
            info = artifact.lstat()
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_size:
                raise RuntimeError("Missing image archive")
            publish(artifact)
