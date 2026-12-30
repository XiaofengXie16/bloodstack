"""Compare engine settings offline on work that belongs to no particular project.

Arms are NAME or "NAME:ENV=VALUE|ENV=VALUE". The name orb uses the local OrbStack.
A guest hook can be supplied through BS_GUEST_TUNE (shell, run as root before work).
"""
import argparse, json, os, re, shutil, statistics, subprocess, sys, tempfile, uuid
from pathlib import Path

here = Path(__file__).resolve().parent
build = here.parents[1] / "build"
kernel = Path(os.getenv("BS_KERNEL", Path.home() /
              "Library/Application Support/com.apple.container/kernels/default.kernel-arm64"))
cli = argparse.ArgumentParser(description=__doc__)
cli.add_argument("arms", nargs="+")
cli.add_argument("--rounds", type=int, default=3)
cli.add_argument("--quick", action="store_true", help="Skip the compile step while screening settings")
cli.add_argument("--compile", action="store_true", help="Run only the parallel compile")
cli.add_argument("--image", default="alpine:3.22")
args = cli.parse_args()


def prepare(sources):
    """Cross-compile a Linux toolchain from the installed Go. Nothing is downloaded."""
    cache = build / "engine-bench"
    if not (cache / "go.tar").is_file():
        shutil.rmtree(cache, ignore_errors=True)
        root = Path(subprocess.check_output(["go", "env", "GOROOT"], text=True).strip()).resolve()
        go = cache / "go"
        (go / "bin").mkdir(parents=True)
        tools = go / "pkg/tool/linux_arm64"
        tools.mkdir(parents=True)
        for name in ("src", "lib"):
            shutil.copytree(root / name, go / name, symlinks=True)
        shutil.copytree(root / "pkg/include", go / "pkg/include")
        for name in ("VERSION", "go.env"):
            shutil.copy(root / name, go / name)
        env = dict(os.environ, GOOS="linux", GOARCH="arm64", CGO_ENABLED="0")
        # One invocation lets Go share and parallelize the work.
        names = ["compile", "asm", "link", "buildid", "preprofile"]
        subprocess.run(["go", "build", "-o", str(tools) + "/", "cmd/go", *["cmd/" + n for n in names]], env=env, check=True)
        (tools / "go").rename(go / "bin/go")
        subprocess.run(["go", "build", "-o", cache / "touch", here / "touch.go"], env=env, check=True)
        subprocess.run(["/usr/bin/tar", "--no-mac-metadata", "--no-xattrs", "-cf", cache / "tmp.tar", "-C", cache, "go"],
                       check=True, env=dict(os.environ, COPYFILE_DISABLE="1"))
        shutil.rmtree(go)
        (cache / "tmp.tar").rename(cache / "go.tar")
    for name in ("go.tar", "touch"):
        os.link(cache / name, sources / name)
    shutil.copy(here / "engine_work.sh", sources / "work.sh")


def bloodstack(sources, settings):
    prefix = (here.parent / "builder-init").read_text().split("ip link set lo up\n")[0]
    with tempfile.TemporaryDirectory(dir=build) as tmp:
        path = Path(tmp)
        (path / "suite").write_text("bench")
        (path / "export").mkdir()
        (path / "init").write_text(prefix + settings.get("BS_GUEST_TUNE", ":") +
                                   "\nmkdir /work/b\ncd /work/b\nsh /sources/work.sh\nexit 0\n")
        (path / "init").chmod(0o755)
        shutil.copyfile(build / "heavy/builder.cpio", path / "ram")
        with (path / "ram").open("ab") as out:
            out.write(bytes(-out.tell() % 4))
            subprocess.run(["cpio", "-o", "-H", "newc"], cwd=path, input=b"init\nsuite\n", stdout=out,
                           stderr=subprocess.DEVNULL, check=True)
        env = dict(os.environ, BS_CPUS="10", BS_MEMORY_MIB="16039")
        env.update(settings)
        text = subprocess.run([build / "boot", settings.get("BS_KERNEL", kernel), path / "ram", "--heavy", sources, path / "data.raw", path / "export"],
                              env=env, stdout=subprocess.PIPE, text=True, timeout=600).stdout
        if "BS_HEAVY_EXIT=0" not in text:
            raise SystemExit(text[-3000:])
        return text


def orb(sources):
    return subprocess.check_output(["docker", "--context", "orbstack", "run", "--rm", "--pull", "never",
        "--network", "none", "--name", "bs-bench-" + uuid.uuid4().hex[:8], "-v", f"{sources}:/sources:ro",
        "-v", "/work", "-w", "/work", args.image, "sh", "/sources/work.sh"], text=True, timeout=600)


arms = {}
for item in args.arms:
    name, _, rest = item.partition(":")
    arms[name] = dict(pair.split("=", 1) for pair in rest.split("|") if pair)
samples = {name: {} for name in arms}
with tempfile.TemporaryDirectory(dir=build) as tmp:
    sources = Path(tmp)
    prepare(sources)
    if args.quick:
        (sources / "quick").touch()
    if args.compile:
        (sources / "compile").touch()
    names = list(arms)
    for index in range(args.rounds):
        shift = index % len(names)
        for name in names[shift:] + names[:shift]:
            text = orb(sources) if name == "orb" else bloodstack(sources, arms[name])
            for key, value in re.findall(r"BS_T (\S+) ([0-9.]+)", text):
                samples[name].setdefault(key, []).append(float(value))
            print(index, name, re.findall(r"BS_CPUS \d+", text), {k: v[-1] for k, v in samples[name].items()},
                  file=sys.stderr, flush=True)
print(json.dumps({"settings": arms, "samples": samples,
                  "median": {n: {k: round(statistics.median(v), 2) for k, v in s.items()} for n, s in samples.items()}}))
