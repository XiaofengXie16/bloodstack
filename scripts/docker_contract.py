"""Exercise a real Docker CLI in an isolated configuration with a fake local Engine."""
import http.server
import os
import re
import subprocess
import tempfile
import threading
from pathlib import Path

events = []


class Engine(http.server.BaseHTTPRequestHandler):
    def reply(self):
        path = re.sub(r"^/v[0-9.]+/", "/", self.path)
        events.append((self.command, path))
        status, content = {
            "/_ping": (200, b"OK"),
            "/containers/json": (200, b"[]"),
            "/containers/demo/start": (204, b""),
            "/containers/demo/stop": (204, b""),
            "/containers/demo": (204, b""),
            "/containers/missing/start": (404, b'{"message":"missing fixture"}'),
        }.get(path.split("?")[0], (500, b'{"message":"unexpected request"}'))
        self.send_response(status)
        self.send_header("Api-Version", "1.51")
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(content)

    do_GET = do_POST = do_DELETE = do_HEAD = reply

    def log_message(self, *args):
        pass


with tempfile.TemporaryDirectory(dir="/tmp") as root:
    env = dict(PATH=os.environ["PATH"], HOME=root, DOCKER_CONFIG=root + "/config",
               DOCKER_HOST="tcp://127.0.0.1:1")
    cli = str(Path(__file__).resolve().parents[1] / "bloodstack")

    def run(*args, ok=True):
        result = subprocess.run(args, env=env, capture_output=True, text=True, timeout=10)
        if (result.returncode == 0) != ok:
            raise RuntimeError((args, result, events))
        return result

    with http.server.HTTPServer(("127.0.0.1", 0), Engine) as server:
        threading.Thread(target=server.serve_forever, daemon=True).start()
        run("docker", "context", "create", "orbstack", "--docker", f"host=tcp://127.0.0.1:{server.server_port}")
        before = run("docker", "context", "show").stdout
        for args, method, path in [
            (["list", "--all"], "GET", "/containers/json"),
            (["start", "demo"], "POST", "/containers/demo/start"),
            (["stop", "demo"], "POST", "/containers/demo/stop"),
            (["rm", "demo"], "DELETE", "/containers/demo"),
            (["start", "missing"], "POST", "/containers/missing/start"),
        ]:
            events.clear()
            result = run(cli, "orb", *args, ok=args[-1] != "missing")
            requests = [(m, p.split("?")[0]) for m, p in events if p != "/_ping"]
            if requests != [(method, path)]:
                raise RuntimeError(events)
            if args[0] == "list" and "all=1" not in events[-1][1]:
                raise RuntimeError(events)
            if args[-1] == "missing" and "missing fixture" not in result.stderr:
                raise RuntimeError(result)
            print("PASS", *args)
        if run("docker", "context", "show").stdout != before:
            raise RuntimeError("default context changed")
        print("PASS default context unchanged")
        if os.getenv("COMPOSE_PLUGIN"):
            plugins = Path(env["DOCKER_CONFIG"]) / "cli-plugins"
            plugins.mkdir(exist_ok=True)
            (plugins / "docker-compose").symlink_to(Path(os.environ["COMPOSE_PLUGIN"]).resolve())
        if os.getenv("COMPOSE_PLUGIN") or os.getenv("CHECK_COMPOSE"):
            manifest = Path(root) / "compose file.yaml"
            manifest.write_text("services:\n  web:\n    image: alpine:3.22\n")
            output = run(cli, "orb", "compose", "-f", str(manifest), "config", "--services")
            if output.stdout.strip() != "web":
                raise RuntimeError(output)
            print("PASS Compose config with spaces in file path")
        server.shutdown()
