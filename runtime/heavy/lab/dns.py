"""Time lookup, connection, handshake and first byte in a disposable guest."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

here = Path(__file__).resolve().parent
build = here.parents[1] / "build"
kernel = Path(os.getenv("BS_KERNEL", Path.home() /
                        "Library/Application Support/com.apple.container/kernels/default.kernel-arm64"))
prefix = (here.parent / "builder-init").read_text().split("udhcpc -nq -i eth0\n")[0]
with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    sources = work / "sources"
    sources.mkdir()
    export = work / "export"
    export.mkdir()
    subprocess.run(["go", "build", "-o", sources / "trace", here / "trace.go"],
                   env=dict(os.environ, CGO_ENABLED="0", GOOS="linux", GOARCH="arm64"), check=True)
    failed = False
    for index, mode in enumerate(["single-request-reopen", "use-vc", "use-vc", "single-request-reopen"]):
        with tempfile.TemporaryDirectory(dir=work) as job:
            path = Path(job)
            (path / "suite").write_text("trace")
            init = path / "init"
            init.write_text(prefix + "udhcpc -nq -i eth0\n" +
                            f'echo "options timeout:1 attempts:3 {mode}" >>/etc/resolv.conf\n' +
                            "/sources/trace\nexit 0\n")
            init.chmod(0o755)
            ramdisk = path / "ramdisk"
            shutil.copyfile(build / "heavy/builder.cpio", ramdisk)
            with ramdisk.open("ab") as out:
                out.write(bytes(-out.tell() % 4))
                subprocess.run(["cpio", "-o", "-H", "newc"], cwd=path, input=b"init\nsuite\n",
                               stdout=out, check=True)
            print(f"Trial {index+1} {mode}", flush=True)
            result = subprocess.check_output([build / "boot", kernel, ramdisk, "--heavy",
                                              sources, path / "data.raw", export],
                                             timeout=65, env=dict(os.environ, BS_CPUS="4", BS_MEMORY_MIB="2048"), text=True)
            print(result, flush=True)
            if "BS_HEAVY_EXIT=0" not in result or result.count(" TTFB ") != 4:
                failed = True
    if failed:
        raise SystemExit("One or more guest requests did not complete")
