"""Exercise OS-level process behavior using harmless local backend executables."""
import concurrent.futures
import os
import signal
import subprocess
import tempfile
from pathlib import Path

cli = str(Path(__file__).resolve().parents[1] / "bloodstack")


def require(value, name):
    if not value:
        raise RuntimeError(name)
    print("PASS", name)


with tempfile.TemporaryDirectory() as folder:
    root = Path(folder)
    env = dict(PATH=folder, HOME=folder, PROBE="a b=c")

    def stub(name, body):
        exe = root / name
        exe.write_text("#!/bin/sh\n" + body + "\n")
        exe.chmod(0o700)

    def run(*args, timeout=5):
        return subprocess.run([cli, *args], capture_output=True, timeout=timeout, env=env)

    stub("container", 'printf "%s" "$PROBE" >&2; /bin/cat')
    payload = bytes(range(256)) * 8192
    proc = subprocess.Popen([cli, "apple", "list"], env=env, stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    data, err = proc.communicate(payload, timeout=5)
    require((proc.returncode, data, err) == (0, payload, b"a b=c"), "binary pipes and environment")
    stub("container", 'echo "$$"; exec /bin/sleep 30')
    with subprocess.Popen([cli, "apple", "run", "fixture"], env=env,
                          stdout=subprocess.PIPE, start_new_session=True) as proc:
        try:
            import select
            require(select.select([proc.stdout], [], [], 5)[0], "backend started")
            require(proc.stdout.readline().strip() == str(proc.pid).encode(), "process identity")
            proc.terminate()
            require(proc.wait(timeout=3) == -signal.SIGTERM, "direct termination")
        finally:
            if proc.poll() is None:
                os.killpg(proc.pid, signal.SIGKILL)
    stub("docker", 'echo "fallback-list"; exit 0')
    stub("container", 'exec /bin/sleep 30')
    result = run("ps", timeout=17)
    require(result.returncode == 124 and b"fallback-list" in result.stdout
            and b"10 seconds" in result.stderr, "hung backend does not suppress second listing")
    stub("container", 'printf "%s" "$3"')
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        def check_item(i):
            name = f"example-{i}"
            result = run("apple", "run", name)
            return result.returncode == 0 and result.stdout == name.encode()
        require(all(pool.map(check_item, range(64))), "64 concurrent invocations after timeout")
    stub("container", "exit 17")
    stub("docker", "exit 19")
    require(run("ps").returncode == 17, "first failure retained")
    stub("container", "exit 0")
    require(run("ps").returncode == 19, "second failure propagated")
    stub("container", 'printf "%s" "$EXTRA_ENV"')
    env["EXTRA_ENV"] = "non-ascii: café ✓" * 1024
    result = run("apple", "list")
    require(result.returncode == 0 and result.stdout == env["EXTRA_ENV"].encode(), "large inherited UTF-8 environment")
    stub("container", 'printf "%s\\n" "$@"')
    words = ["", "two words", "中文", "'quoted'", "end"] * 1024
    result = run("apple", "run", "alpine", *words)
    require(result.returncode == 0 and result.stdout == ("\n".join(["run", "--rm", "alpine"] + words) + "\n").encode(),
            "large argument vector with empty and UTF-8 values")
