"""Boot a disposable Linux Docker host in BloodStack for large application builds."""
import argparse
import os
import stat
import time
from pathlib import Path
import shutil
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument("--suite", choices=["smoke", "all", "arm64", "amd64", "edx", "grafana", "build"], default="all")
parser.add_argument("context", nargs="?", type=Path)
parser.add_argument("-f", "--file", default="Dockerfile")
parser.add_argument("--build-arg", action="append", default=[])
parser.add_argument("--output", type=Path)
parser.add_argument("--tag", default="bloodstack:local")
args = parser.parse_args()
started = time.monotonic()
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
here = Path(__file__).resolve().parent
build = here.parent / "build"
work = build / "heavy"
fixtures = Path.home() / "Library/Caches/bloodstack/sources"
kernel = Path(os.getenv("BS_KERNEL", Path.home() / "Library/Application Support/com.apple.container/kernels/default.kernel-arm64"))
builder = args.suite == "build"
base = work / ("builder.cpio" if builder else "base.cpio")
if not base.is_file():
    script = "prepare-builder.sh" if builder else "prepare.sh"
    parser.error(f"Run sh runtime/heavy/{script} first")
with tempfile.TemporaryDirectory(dir=None if builder else work) as tmp:
    folder = Path(tmp)
    if builder and context in folder.resolve().parents:
        parser.error("Choose a context that excludes the VM temporary directory")
    root = folder / "root.cpio"
    shutil.copyfile(base, root)
    shutil.copy2(here / ("builder-init" if builder else "init"), folder / "init")
    (folder / "suite").write_text(args.suite)
    with root.open("ab") as out:
        out.write(bytes(-out.tell() % 4))
        subprocess.run(["cpio", "-o", "-H", "newc"], input=b"init\nsuite\n", cwd=folder, stdout=out, check=True)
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
        for arg in args.build_arg:
            options.extend(["--opt", "build-arg:" + arg])
        if any("\n" in arg or "\r" in arg for arg in options):
            parser.error("Multiline options are unsupported")
        (output / "options").write_text("\n".join(options) + "\n")
        if os.getenv("BS_PROFILE_BUILD") == "1":
            (output / "profile").touch()
        dns = os.getenv("BS_BUILDER_DNS", "tcp")
        if dns not in ("tcp", "udp"):
            parser.error("BS_BUILDER_DNS must be tcp or udp")
        if dns == "udp":
            (output / "udp").touch()
        if os.getenv("BS_PACK_CONTEXT") == "1":
            # Snapshot trusted, clean trees only. BuildKit still applies ignore rules.
            subprocess.run(["/usr/bin/tar", "--no-mac-metadata", "--no-xattrs",
                            "-cf", sources / "context.tar", "-C", context, "."],
                           env=dict(os.environ, COPYFILE_DISABLE="1"), check=True)
            (output / "packed").touch()
        else:
            sources = context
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
    memory = {"smoke": "2048", "amd64": "8192", "grafana": "16384", "build": "8192"}.get(args.suite, "12288")
    env = os.environ.copy()
    env.setdefault("BS_CPUS", "8")
    env.setdefault("BS_MEMORY_MIB", memory)
    print(f"Guest CPUs={env['BS_CPUS']} memoryMiB={env['BS_MEMORY_MIB']}", flush=True)
    with subprocess.Popen([build / "boot", kernel, root, "--heavy", sources, folder / "data.raw", *extra],
                          env=env, stdout=subprocess.PIPE) as vm:
        try:
            ok = False
            for line in vm.stdout:
                print(line.decode(errors="replace").rstrip(), flush=True)
                if line.strip() in (b"BS_BUILD_BEGIN", b"BS_BUILD_END"):
                    print(f"Elapsed {time.monotonic()-started:.2f}s", flush=True)
                if b"Kernel panic" in line:
                    raise RuntimeError("Linux boot failed")
                if line.strip() == b"BS_HEAVY_EXIT=0":
                    ok = True
            if vm.wait() or not ok:
                raise SystemExit(1)
        finally:
            vm.kill()
    if args.suite == "build":
        artifact = output / "image.tar"
        info = artifact.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or not info.st_size:
            raise RuntimeError("Missing image archive")
        with tempfile.TemporaryDirectory(dir=args.output.parent) as stage:
            ready = Path(stage) / "image.tar"
            shutil.move(artifact, ready)
            ready.chmod(0o600)
            os.link(ready, args.output)
        print(f"Saved {args.output} in {time.monotonic() - started:.2f}s including boot and export")
