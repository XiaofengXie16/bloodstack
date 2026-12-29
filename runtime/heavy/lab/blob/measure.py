"""Run the transfer experiment in an isolated guest, outside timed builds."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

here = Path(__file__).resolve().parent
build = here.parents[2] / "build"
kernel = Path(os.getenv("BS_KERNEL", Path.home() /
              "Library/Application Support/com.apple.container/kernels/default.kernel-arm64"))
stream = sys.argv[1:2] == ["--stream"]
repo, digest = sys.argv[2:] if stream else sys.argv[1:]
program = here / ("stream/main.go" if stream else "main.go")
if not re.fullmatch("https://[a-zA-Z0-9./_-]+", repo) or not re.fullmatch("sha256:[a-f0-9]{64}", digest):
    raise SystemExit("Expected public HTTPS URL and SHA-256 digest")
with tempfile.TemporaryDirectory() as tmp:
    work = Path(tmp)
    sources = work / "sources"
    sources.mkdir()
    export = work / "export"
    export.mkdir()
    subprocess.run(["go", "build", "-o", sources / "measure", program],
                   env=dict(os.environ, CGO_ENABLED="0", GOOS="linux", GOARCH="arm64"), check=True)
    (work / "suite").write_text("measure")
    init = work / "init"
    prefix = (here.parents[1] / "builder-init").read_text().split("buildkitd --oci-worker=")[0]
    init.write_text(prefix + f"/sources/measure {repo} {digest}\nexit 0\n")
    init.chmod(0o755)
    root = work / "ramdisk"
    shutil.copyfile(build / "heavy/builder.cpio", root)
    with root.open("ab") as out:
        out.write(bytes(-out.tell() % 4))
        subprocess.run(["cpio", "-o", "-H", "newc"], cwd=work, input=b"init\nsuite\n",
                       stdout=out, check=True)
    result = subprocess.check_output([build / "boot", kernel, root, "--heavy", sources,
                                      work / "data.raw", export], timeout=330,
                                     env=dict(os.environ, BS_CPUS="4", BS_MEMORY_MIB="2048"), text=True)
    for line in result.splitlines():
        if line.startswith(("BYTES", "TRANSFER", "FAIL", "panic:", "PLAIN_SHA256", "BS_HEAVY_EXIT")):
            print(line)
    if "BS_HEAVY_EXIT=0" not in result or result.count("verified=true") != (8 if stream else 6):
        raise SystemExit("Incomplete transfer experiment")
