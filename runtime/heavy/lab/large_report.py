"""Summarize completed Grafana runs. Keep the two arms and recipe experiment separate."""
import json
from pathlib import Path
import re
import sys


def one(pattern, text):
    values = set(re.findall(pattern, text, re.M))
    if len(values) != 1:
        raise ValueError(f"Expected one value for {pattern}, found {values}")
    return values.pop()


def summarize(log, engine):
    one("^PASS grafana$", log)
    one(r'^\s*"database":\s*"ok",?$', log)
    if engine not in ("orb","orb_pipeline"):
        one("^BS_HEAVY_EXIT=0$", log)
    rows = {}
    for name, step in [("go_base", "go-builder 1/36"), ("modules", "go-builder 23/36"),
                       ("backend", "go-builder 36/36"), ("install", "js-builder 12/16"),
                       ("frontend", "js-builder 16/16")]:
        pattern = step.replace(" ", r"\s+")
        number = one(r"^#(\d+) \[" + pattern + r"\]", log)
        rows[name] = max(map(float, re.findall(r"^#" + number + r" DONE ([\d.]+)s$",log,re.M)))
        if name == "backend" and engine in ("pipeline","orb_pipeline","scratch"):
            rows["combined_backend"] = rows.pop("backend")
            rows["manifest_copy"] = rows.pop("modules")
            rows["modules_finished"] = float(one(r"^#"+number+r" ([\d.]+) BS_MODULES_DONE$",log))
        if name == "backend":
            rows["wire_finished"] = float(one(r"^#"+number+r" ([\d.]+) wire: .*wrote .*wire_gen.go",log))
            rows["server_compile_started"] = float(one(r"^#"+number+r" ([\d.]+) go build .*linux-arm64/grafana ./pkg/cmd/grafana$",log))
        if name == "modules" and "BS_STDLIB_DONE" in log:
            rows["stdlib_finished"] = float(one(r"^#"+number+r" ([\d.]+) BS_STDLIB_DONE$", log))
    if engine in ("experiment","pipeline"):
        rows["cli_seconds_before_exit"] = float(one(r"^Saved .* in ([\d.]+)s including boot and export$",log))
    else:
        engine = {"orb_pipeline":"orb","scratch":"bloodstack"}.get(engine,engine)
        rows["wall_seconds"] = float(one("^"+engine+r" ([\d.]+)$",log))
        rows["archive_bytes"] = int(one("^"+engine+r" archive_bytes (\d+)$",log))
    return rows


if __name__ == "__main__":
    combined = Path(sys.argv[1]).read_text()
    end = re.search(r"^bloodstack [0-9.]+$", combined, re.M).end()
    bs, orb = combined[:end], combined[end:]
    result = {"bloodstack":summarize(bs,"bloodstack"),"orb":summarize(orb,"orb")}
    if len(sys.argv)>2:
        result["experiment"]=summarize(Path(sys.argv[2]).read_text(),"experiment")
    if len(sys.argv)>3:
        result["pipeline"]=summarize(Path(sys.argv[3]).read_text(),"pipeline")
    if len(sys.argv)>4:
        result["orb_pipeline"]=summarize(Path(sys.argv[4]).read_text(),"orb_pipeline")
    if len(sys.argv)>5:
        log=Path(sys.argv[5]).read_text()
        one("^BS_VOLATILE_SCRATCH$",log)
        result["scratch"]=summarize(log,"scratch")
    print(json.dumps(result,indent=2))
