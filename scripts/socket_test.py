"""Exercise the native client's Unix socket framing on a synthetic local engine."""
import json
import socket
import subprocess
import tempfile
import time
from pathlib import Path

cli = str(Path(__file__).resolve().parents[1] / "bloodstack")


def check(label, response, expected, status=0, stall=False):
    with tempfile.TemporaryDirectory(dir="/tmp") as folder, socket.socket(socket.AF_UNIX) as server:
        address = folder + "/engine.sock"
        server.bind(address)
        server.listen(1)
        server.settimeout(6)
        with subprocess.Popen([cli, "ids", "--socket", address],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            with server.accept()[0] as conn:
                conn.settimeout(6)
                request = b""
                while not request.endswith(b"\r\n\r\n"):
                    chunk = conn.recv(4096)
                    if not chunk or len(request) > 8192:
                        raise RuntimeError("bad request")
                    request += chunk
                if not request.startswith(b"GET /v1.44/containers/json HTTP/1.0\r\n"):
                    raise RuntimeError("unexpected API request")
                conn.sendall(response[:17])
                time.sleep(.005)
                if not stall:
                    conn.sendall(response[17:])
                    conn.shutdown(socket.SHUT_WR)
                out, err = proc.communicate(timeout=7)
            if proc.returncode != status or out != expected:
                raise RuntimeError((label, proc.returncode, out[:80], err[:100]))
        print("PASS", label)


header = b"HTTP/1.0 200 OK\r\n\r\n"
rows = [{"Id": f"{i:012x}" + "a"*52, "Labels": {"Id": "ignored"},
         "Names": [f"/service-{i}"], "Command": "sleep 60"} for i in range(5000)]
check("fragmented 5000 rows", header + json.dumps(rows).encode(),
      b"".join(f"{i:012x}\n".encode() for i in range(len(rows))))
check("invalid last row produces no partial output", header + json.dumps(rows + [{}]).encode(), b"", 1)
check("truncated body", b"HTTP/1.0 200 OK\r\nContent-Length: 20\r\n\r\n[]", b"", 1)
check("stalled server", header, b"", 124, stall=True)
check("valid empty response after failure", header + b"[]", b"")
