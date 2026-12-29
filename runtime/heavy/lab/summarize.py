"""Extract per-stage evidence for the blog comparison from cold_compare stderr."""
import json
import re
import sys
from pathlib import Path

def parse(path):
    trial = {}
    phases = {}
    for line in Path(path).read_text().splitlines():
        if match := re.search(r"^#\d+ sha256:[a-f0-9]+ 79\.85MB / 79\.85MB ([0-9.]+)s done",line):
            trial["largest_blob_transfer"] = float(match[1])
        if match := re.search(r"^#\d+ extracting sha256:150343080e98b6404d6942fb7ade24a214b2ee4db45291550d433a73d83de4f0 ([0-9.]+)s done",line):
            trial["largest_blob_extract"] = float(match[1])
        if line.startswith("BS_NETWORK_RX_BYTES="):
            trial["network_rx_bytes"] = int(line.split("=")[1])
        if line.startswith("Verified 60 embedded files"):
            trial["verified"] = True
        if match := re.match(r"(bloodstack|orb|no_prefetch) archive_bytes (\d+)", line):
            trial["bytes"] = int(match[2])
        if match := re.match(r"#(\d+) (.*)", line):
            step, text = match.groups()
            for pattern, label in [
                ("resolve image config for docker-image", "frontend"),
                ("FROM docker.io/oven/bun", "bun_base"),
                ("docker-image://docker.io/oven/bun", "bun_fetch"),
                ("bun install --frozen-lockfile", "install"),
                ("RUN bun run build", "compile"),
                ("exporting to docker image format", "export")
            ]:
                if pattern in text:
                    phases[step] = label
            if text.startswith("DONE ") and step in phases:
                trial[phases[step]] = float(text.split()[1].removesuffix("s"))
        if match := re.fullmatch(r"(bloodstack|orb|no_prefetch) ([0-9.]+)", line):
            if not trial.get("verified"):
                raise ValueError("No application check for trial")
            yield dict(engine=match[1], seconds=float(match[2]), **trial)
            trial, phases = {}, {}
    if trial or phases:
        raise ValueError("Truncated build log")

if __name__ == "__main__":
    print(json.dumps({Path(path).stem: list(parse(path)) for path in sys.argv[1:]}, indent=2))
