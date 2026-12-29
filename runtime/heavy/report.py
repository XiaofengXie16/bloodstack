"""Summarize completed Grafana logs without treating failed builds as timings."""
import json
from pathlib import Path
import re
import sys


def summarize(path):
    log = path.read_text(errors="replace")

    def one(pattern):
        matches = re.findall(pattern, log, re.MULTILINE)
        if len(matches) != 1:
            raise ValueError(f"{path}: expected one match for {pattern}")
        return matches[0]

    one(r"^PASS grafana$")
    one(r'^\s*"database":\s*"ok",?$')
    if "BS_HEAVY_EXIT=" in log or "udhcpc:" in log:
        one(r"^BS_HEAVY_EXIT=0$")
    stages = {}
    overlap = "Overlapping module downloads" in log
    commands = ("yarn build", "set -e;") if overlap else ("go mod download", "yarn build", "make build-go")
    for command in commands:
        ids = set(re.findall(r"^#(\d+) \[.*?\] RUN (?:[A-Z]+=[0-9]+ )?" + re.escape(command), log, re.M))
        if len(ids) != 1:
            raise ValueError(f"{path}: ambiguous stage {command}")
        label = "combined Go build" if command == "set -e;" else command
        stages[label] = float(one(r"^#" + ids.pop() + r" DONE ([\d.]+)s$"))
    return dict(log=path.name, image=one(r"^(sha256:[a-f0-9]{64}) arm64$"),
                build_seconds=int(one(r"^BUILT grafana (\d+)s$")),
                stage_seconds=stages, shutdown_io_errors=log.count("I/O error, dev vda"))


if __name__ == "__main__":
    print(json.dumps([summarize(Path(p)) for p in sys.argv[1:]], indent=2))
