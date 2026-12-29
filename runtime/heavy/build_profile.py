"""Report long build steps and guest utilization without recording command arguments."""
import argparse
import json
from pathlib import Path
import re


def analyze(lines):
    stages, done, samples, sample = {}, {}, [], {}
    network = None
    for line in lines:
        line = line.strip()
        match = re.match(r"^#(\d+) \[([^\]]+)\] ([A-Z]+)\b", line)
        if match:
            number, stage, operation = match.groups()
            stages[number] = {"step": int(number), "stage": " ".join(stage.split()), "operation": operation}
        match = re.fullmatch(r"#(\d+) DONE ([0-9.]+)s", line)
        if match:
            number, seconds = match.groups()
            done[number] = max(done.get(number, 0), float(seconds))
        if line.startswith("BS_CPU "):
            sample = {"cpu": list(map(int, line.split()[1:]))}
        if line.startswith("BS_SAMPLE "):
            sample["time"] = float(line.split()[1])
        if line.startswith("BS_MEM_KB "):
            sample["mem"] = int(line.split()[1])
        if line.startswith("BS_RX "):
            sample["rx"] = int(line.split()[1])
            if all(k in sample for k in ("cpu", "mem", "time")):
                samples.append(sample)
            sample = {}
        if line.startswith("BS_NETWORK_RX_BYTES="):
            network = int(line.split("=")[1])
    steps = [dict(stages[k], seconds=v) for k, v in done.items() if k in stages]
    intervals = []
    for a,b in zip(samples,samples[1:]):
        delta = [y-x for x,y in zip(a["cpu"],b["cpu"])]
        dt = b["time"] - a["time"]
        total = sum(delta)
        if dt <= 0 or total <= 0 or len(delta) != 8:
            continue
        intervals.append(dict(end_s=b["time"], duration_s=round(dt,2),
                              busy_pct=round(100*(total-delta[3]-delta[4]-delta[7])/total,1),
                              io_wait_pct=round(100*delta[4]/total,1),
                              available_mib=round(b["mem"]/1024),
                              rx_MB_s=round((b["rx"]-a["rx"])/dt/1e6,2)))
    return {"steps": sorted(steps,key=lambda x:-x["seconds"]), "intervals": intervals,
            "network_rx_bytes": network}


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("log",type=Path)
    cli.add_argument("--json",action="store_true")
    args = cli.parse_args()
    with args.log.open(errors="replace") as f:
        result = analyze(f)
    if args.json:
        print(json.dumps(result,indent=2))
    else:
        print("Longest completed steps (may overlap)")
        for s in result["steps"][:10]:
            print(f"#{s['step']:<4} {s['seconds']:>7.1f}s  {s['stage']}  {s['operation']}")
        if result["intervals"]:
            print("End (s)    CPU busy   I/O wait   Available MiB   RX MB/s")
        for t in result["intervals"]:
            print(f"{t['end_s']:7.2f} {t['busy_pct']:9.1f}% {t['io_wait_pct']:9.1f}% {t['available_mib']:14} {t['rx_MB_s']:9.2f}")
