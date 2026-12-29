"""Paired CLI comparisons on Linux and macOS. No shell, no third-party libraries."""
import argparse
import json
import math
import os
import platform
import random
import shutil
import signal
import statistics
import sys
import tempfile
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
METRICS = ("wall_ms", "cpu_ms", "peak_mib")
# Absolute allowances for the upper confidence bound on median overhead.
LIMITS = {"rows": (0, 0, 0), "ids": (0, 0, 0), "noop": (6, 4, 6), "list": (10, 6, 8), "run": (45, 12, 10)}
MEDIAN = statistics.median


def measure(command, env):
    with subprocess.Popen([env["BS_METER"], *command], stdout=subprocess.PIPE,
                          env=env, start_new_session=True, text=True) as proc:
        try:
            output, _ = proc.communicate(timeout=30)
        except BaseException:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            raise
        if proc.returncode:
            raise RuntimeError(f"meter or command failed: {command}")
    wall, cpu, rss = map(float, output.split())
    if wall <= 0 or min(cpu, rss) < 0:
        raise RuntimeError("Incomplete process accounting")
    return dict(zip(METRICS, (wall, cpu, rss)))


def bounds(deltas):
    # Distribution-free one-sided 95% upper confidence bound on the median.
    n = len(deltas)
    k = next(i for i in range(n) if sum(math.comb(n, j) for j in range(i+1)) >= .95 * 2**n)
    return sorted(deltas)[k]


def summarize(pairs, metric, limit):
    a = [p["direct"][metric] for p in pairs]
    b = [p["bloodstack"][metric] for p in pairs]
    diff = [y-x for x, y in zip(a, b)]
    ratios = [y/x for x, y in zip(a, b) if x > 0 and y > 0]
    ratio = bounds(ratios) if len(ratios) == len(a) else None
    upper = bounds(diff)
    return dict(direct=MEDIAN(a), bloodstack=MEDIAN(b), p95=sorted(b)[math.ceil(.95*len(b))-1],
                delta=MEDIAN(diff), upper=upper, budget=limit, passed=upper <= limit,
                ratio_upper=ratio, advantage=ratio is not None and ratio <= .80)


def compare(case, direct, wrapper, env, count):
    commands = {"direct": direct, "bloodstack": wrapper}
    rng = random.Random(821)
    pairs = []
    for i in range(count + 3):
        order = list(commands)
        rng.shuffle(order)
        sample = {key: measure(commands[key], env) for key in order}
        if i >= 3:
            pairs.append(sample)
    if case != "noop" and any(MEDIAN(p[key][m] for p in pairs) <= 0
                              for m in METRICS for key in commands):
        raise RuntimeError("Missing median measurements")
    results = {m: summarize(pairs, m, limit) for m, limit in zip(METRICS, LIMITS[case])}
    return dict(case=case, commands=commands, metrics=results, samples=pairs)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("backend", choices=["noop", "orb", "apple", "ids", "rows"])
    ap.add_argument("--pairs", default=31, type=int)
    ap.add_argument("--require-advantage", action="store_true")
    ap.add_argument("--against", choices=["apple", "orb", "desktop-linux", "colima"])
    ap.add_argument("--socket", type=Path)
    args = ap.parse_args()
    if args.backend in ("ids", "rows"):
        if not args.socket or not args.socket.is_absolute() or args.against:
            ap.error("native comparisons require --socket /absolute/path")
    elif args.socket:
        ap.error("--socket requires ids or rows")
    if not 21 <= args.pairs <= 501:
        ap.error("use 21 to 501 pairs")
    if (args.require_advantage or args.against) and args.backend == "noop":
        ap.error("use a real backend for the advantage check")
    env = os.environ.copy()
    baseline = args.against or args.backend
    report = dict(baseline=baseline, platform=platform.platform(), backend=args.backend, pairs=args.pairs,
                  commit=env.get("GITHUB_SHA"), cases=[])
    cli = str(ROOT / "bloodstack")
    with tempfile.TemporaryDirectory() as tmp:
        env["BS_METER"] = str(Path(tmp) / "meter")
        subprocess.run(["cc", "-O2", "-Wall", "-Wextra", "-Werror", str(ROOT / "scripts/meter.c"),
                        "-o", env["BS_METER"]], check=True)
        if args.backend in ("ids", "rows"):
            direct = ["docker", "--host", "unix://" + str(args.socket), "ps", "-q"]
            native = [cli, "ids", "--socket", str(args.socket)]
            if args.backend == "rows":
                native[1] = "list"
                direct[-1:] = ["--format", "{{.ID}}\t{{.Names}}\t{{.Image}}\t{{.State}}"]
            for key in ["DOCKER_CONTEXT", "DOCKER_HOST", "DOCKER_TLS_VERIFY", "DOCKER_API_VERSION"]:
                env.pop(key, None)
            expected = subprocess.check_output(direct, env=env, timeout=10)
            actual = subprocess.check_output(native, env=env, timeout=10)
            if args.backend == "rows":
                expected = b"".join(b"\t".join(line.split()) + b"\n" for line in expected.splitlines())
            if not expected.strip() or actual != expected:
                raise RuntimeError("need a stable nonempty workload with identical rows")
            cases = [(args.backend, direct, native)]
        elif args.backend == "noop":
            stub = Path(tmp) / "container"
            stub.symlink_to(shutil.which("true") or "/usr/bin/true")
            env["PATH"] = tmp + os.pathsep + env["PATH"]
            cases = [("noop", [str(stub), "list"], [cli, "apple", "list"])]
        else:
            apple = baseline == "apple"
            direct = ["container"] if apple else ["docker", "--context", "orbstack" if baseline == "orb" else baseline]
            wrapper = [cli, args.backend]
            run = ["alpine:3.22", "true"]
            cases = [("list", direct + ["list" if apple else "ps"], wrapper + ["list"]),
                     ("run", direct + ["run", "--rm"] + run, wrapper + ["run"] + run)]
            if baseline != args.backend:
                # Different engines may have different container counts.
                cases = cases[1:]
        for case in cases:
            report["cases"].append(compare(*case, env, args.pairs))
    rows = [f"### BloodStack ({args.backend}) vs direct {baseline} CLI ({args.pairs} pairs)",
            "", "| Case | Metric | Direct median | BloodStack median | BloodStack p95 | Added (upper 95%) | Budget | Gate | 20% better? |",
            "|---|---|---:|---:|---:|---:|---:|---|---|"]
    passed = True
    for case in report["cases"]:
        for metric, r in case["metrics"].items():
            passed &= r["passed"] and (not args.require_advantage or r["advantage"])
            rows.append(f"| {case['case']} | {metric} | {r['direct']:.3f} | {r['bloodstack']:.3f} | "
                        f"{r['p95']:.3f} | {r['upper']:+.3f} | {r['budget']} | "
                        f"{'PASS' if r['passed'] else 'FAIL'} | {'yes' if r['advantage'] else 'no'} |")
    rows += ["", "CPU and peak RSS cover the client process. Daemons and VMs are excluded.", ""]
    summary = "\n".join(rows)
    print(summary)
    if env.get("GITHUB_STEP_SUMMARY"):
        with open(env["GITHUB_STEP_SUMMARY"], "a") as output:
            print(summary, file=output)
    print(json.dumps(report, separators=(",", ":")))
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
