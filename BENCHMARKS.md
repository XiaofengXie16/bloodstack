# Performance verification

## Docker engine against OrbStack

One Apple M1 Max, 32 GB, December 30, 2026. Both engines were driven by the same Docker client, with 10 CPUs and about 16 GB each. Medians of seven rounds with alternating order. OrbStack stayed running throughout. [Samples](runtime/engine/results.json). Reproduce with `python3 runtime/engine/compare.py --rounds 7`.

| Case | BloodStack | OrbStack | BloodStack wins |
|---|---:|---:|---:|
| Start and exit a container | 190 ms | 301 ms | 6/7 |
| Run a command in a container | 62 ms | 53 ms | 3/7 |
| Cached build | 263 ms | 358 ms | 7/7 |
| Rebuild after an edit | 268 ms | 678 ms | 7/7 |
| Bind mount: write 3,000 files | 950 ms | 520 ms | 0/7 |
| Bind mount: read 3,000 files | 390 ms | 100 ms | 0/7 |
| Bind mount: list and stat | 140 ms | 70 ms | 0/7 |
| Bind mount: reread 512 MB | 20 ms | 50 ms | 7/7 |
| Volume: write 1 GB and sync | 320 ms | 670 ms | 7/7 |
| Volume: 300 fsyncs | 270 ms | 1,040 ms | 7/7 |
| Container layer: 20,000 files | 320 ms | 480 ms | 7/7 |
| Download 512 MB from a published port | 1,124 ms | 598 ms | 0/7 |

- **Fsync is not a like-for-like win.** BloodStack asks macOS for `fsync`, which does not force the drive's own cache to flush. OrbStack's setting is unknown.
- **OrbStack gives memory back and BloodStack does not.** A container that wrote and read a 6 GB file left both VMs at 6 to 7 GB. After 30 seconds OrbStack was back at 0.14 GB, while BloodStack still held 7.1 GB a minute later. Both of two runs agreed. One idle container took 0.73 GB in BloodStack and 0.13 to 0.20 GB in OrbStack. With no containers BloodStack shuts its VM down, and the next `docker run` took 1.1 to 1.2 s.
- **Cold blog build, tuned kernel against the Apple Container kernel:** 13.6 s against 15.0 s, winning 5 of 6 alternating pairs. The compile step did not change, and network time varies between runs.
- **Cold Grafana build, unmodified recipe:** OrbStack won both pairs, 269.8 s against 279.0 s and 322.3 s against 343.1 s. The spread within each engine is larger than the gap.
- **Repeat builds:** `vm build` on the blog fell from 14.4 s to 2.1 s once its store persisted.

## Image builds against OrbStack

Same Mac and date. Medians of alternating rounds with real `docker build` clients, base images already local. [Samples](runtime/engine/builds.json).

Until the image can run, this engine against `docker build` in OrbStack:

| Case | BloodStack | OrbStack | BloodStack wins |
|---|---:|---:|---:|
| One small edit in a 480 MB project | 0.20 s | 0.54 s | 10/10 |
| 72 MB of new files | 0.57 s | 0.88 s | 10/10 |
| JavaScript app, one edit | 1.99 s | 2.76 s | 10/10 |
| 300 changed files out of 30,000 | 2.63 s | 3.39 s | 10/10 |
| Four large builds at once | 2.76 s | 3.02 s | 9/10 |
| 480 MB of new files (generated) | 2.92 s | 3.07 s | 8/10 |
| JavaScript app, no build cache, downloads kept | 6.35 s | 6.17 s | 4/9 |

Until the image is a file, `bloodstack vm build` against `docker build` and `docker save` in OrbStack. BloodStack compresses new layers and OrbStack's file is uncompressed, so the files differ in size:

| Case | BloodStack | OrbStack | BloodStack wins |
|---|---:|---:|---:|
| One small edit in a 480 MB project | 0.54 s | 2.45 s | 8/8 |
| 72 MB of new files | 1.11 s | 1.22 s | 8/8 |
| JavaScript app, one edit | 2.43 s | 3.61 s | 8/8 |
| 300 changed files out of 30,000 | 3.81 s | 4.87 s | 8/8 |
| Four large builds at once | 6.26 s | 4.42 s | 0/8 |
| 480 MB of new files (generated) | 5.94 s | 5.22 s | 0/8 |
| 480 MB of new files (real packages) | 5.50 s | 5.20 s | 2/8 |

**Repeated builds are faster than in OrbStack when the image only has to be ready to run.** OrbStack writes large images to a file faster. Without a build cache the two are about even, because most of the time is the project's own install and compile steps.

## Start here for cold builds

For runtime optimization, prioritize large, verified application builds. The results below were collected on one Apple Silicon Mac and committed in [d1bfe5d](https://github.com/XiaofengXie16/bloodstack/commit/d1bfe5dedc13a0f6c28902e96d0039cf3374e97a). Lower elapsed time is better.

| Workload and configuration | BloodStack | OrbStack | Evidence |
|---|---:|---:|---|
| Grafana 11.5.1, separate Go download | 304.575 s | 283.731 s | [One pair](runtime/heavy/lab/large-results.json) |
| Grafana, overlap Go download with build | 265.500 s | 254.214 s | [One run each](runtime/heavy/lab/LARGE.md) |
| React and Bun blog, matched gzip level 1 | 14.046 s | 15.592 s | [Four-pair medians](runtime/heavy/lab/stages.json), key `matched` |

**Grafana still missed parity.** Overlap saved about 39 seconds on BloodStack, but OrbStack also benefited. Its lead was 11.3 seconds with the same recipe. The change is an opt-in experiment for compatible Go stages. The small JS result does not establish a general speed advantage.

### Where to investigate

- Start with the [Grafana analysis](runtime/heavy/lab/LARGE.md), [baseline samples](runtime/heavy/lab/large-profile.json) and [overlap samples](runtime/heavy/lab/pipeline-profile.json). Go module download and backend compilation accounted for 275.8 seconds in sequence. Frontend work overlapped them. Adding all stage times double-counts work.
- Compare module resolution and server compilation on both engines. The Go base image took only 5.6 seconds on BloodStack. The older standard-library and disposable-disk experiments did not establish a gain.
- [PostHog and Open edX](runtime/heavy/README.md) are compatibility checks. Debian archive retries, an AMD64 installation failure and an incomplete Open edX provision preclude a head-to-head speed claim.
- [Cold JS experiments](runtime/heavy/lab/README.md), [image transfer trials and HTTP 429 failure](runtime/heavy/lab/PULLS.md), and [earlier builds with installed dependencies](runtime/BUILDS.md) answer different questions. Keep their results separate.

### Repeat Grafana on a development Mac

Use [Blood 0.0.26](README.md#build), Python 3.10+, Xcode Command Line Tools, a compatible Linux ARM64 kernel and a running local OrbStack. Follow the [builder setup](runtime/heavy/COLD.md) for prerequisites. The original Mac used 10 CPUs and roughly 16 GiB per VM. Check OrbStack's allocation separately. Allow room for the [disposable disk](runtime/heavy/README.md) and several GB of downloads.

Run from the repository root. The source downloader expects a fresh cache. If the pinned Grafana tree already exists, reuse it after checking its provenance. Do not delete another user's cache. The fixture generator works in a new copy and applies the [same documented compatibility changes](runtime/heavy/lab/LARGE.md) to both engines.

```sh
set -eu
blood build -o bloodstack
sh runtime/build.sh
sh runtime/heavy/prepare-builder.sh
export PATH="$PWD/runtime:$PATH"
export BS_CPUS=10 BS_MEMORY_MIB=16039 BS_GZIP_LEVEL=1 BS_PACK_CONTEXT=1 BS_PROFILE_BUILD=1
unset BS_PREFETCH BS_BUILDER_DNS
if [ ! -d "$HOME/Library/Caches/bloodstack/sources/grafana" ]; then
    python3 runtime/heavy/sources.py
fi
out=$(mktemp -d)
echo "Results in $out"
python3 runtime/heavy/lab/grafana-context.py "$out/base"
python3 runtime/heavy/lab/go-pipeline.py "$out/base" "$out/parallel" --start-at 'RUN make build-go '
for variant in base parallel; do
    python3 runtime/heavy/cold_compare.py "$out/$variant" --pairs 1 --match-gzip \
        --check-script runtime/heavy/lab/check-grafana.sh \
        >"$out/$variant.json" 2>"$out/$variant.log"
    cat "$out/$variant.json"
    grep 'PASS grafana' "$out/$variant.log"
done
```

This runs four complete builds. Require two successful health and login checks per variant. A failed build is a failed trial. Keep the log and record the failure separately. The original overlap runs used separate invocations, with the BloodStack time printed just before CLI exit. The loop above uses the same outer timer for both engines going forward.

### Measurement contract for future runs

1. Use an empty BuildKit store for each build. Keep the source revision, base digests, platform, compression and verification command identical. Include builder startup and export to a local Docker archive. The OrbStack VM is already running. BloodStack shuts down its VM before returning. Archive loading, health checks and OrbStack builder removal happen outside the timer.
2. For a performance claim, increase `--pairs` and alternate the starting engine. Record individual times, wins, failures, medians and any slow regressions. Note network conditions and registry limits. A single fast run is insufficient.
3. For stage analysis, run `python3 runtime/heavy/build_profile.py LOG --json` on a **single** BloodStack build log. Split paired logs at engine boundaries first because BuildKit reuses step numbers. Guest CPU and receive counters cover the whole VM.
4. Commit sanitized results, test commands, environment, source and runtime revisions, and caveats together. Keep private logs, source trees, image archives and VM disks out of Git. Historical results here include extracted measurements, not every raw console log.

## CLI and routing checks

Every push and pull request runs a no-op comparison on Linux and macOS. Linux also exercises a real Docker Engine on an isolated CI runner. Its disposable Docker context is named orbstack for routing. It is not running OrbStack. Open the Check workflow summary for median and p95 results and the job log for the raw paired samples. The CI budgets below are initial engineering limits, subject to review as samples accumulate.

| Case | Added elapsed ms | Added CPU ms | Added peak RSS MiB |
|---|---:|---:|---:|
| Invoke a no-op executable | 6 | 4 | 6 |
| List running containers | 10 | 6 | 8 |
| Run and remove cached Alpine | 45 | 12 | 10 |

The regular gate fails when the one-sided 95% upper confidence bound for the median paired difference exceeds any budget. The separate release-tag check requires a 20% reduction in **every** metric for each real case against the direct CLI. A wrapper usually adds overhead. A release-tag run is expected to fail until an implementation demonstrates an advantage. Failing CI does not prevent someone with repository access from creating tags or publishing manually.

## Reproduce

Build with scripts/check.sh. Use Python 3.9+ and a C compiler. Check that the selected Docker contexts point to disposable local engines. The run benchmark creates and removes temporary containers. With 31 pairs and 3 warmups there are 68 runs. Do not use production contexts. Preload identical Alpine 3.22 images and check digests before comparing engines.

```sh
python3 scripts/benchmark.py noop
python3 scripts/benchmark.py apple
python3 scripts/benchmark.py orb
python3 scripts/benchmark.py apple --against orb --require-advantage
python3 scripts/benchmark.py apple --against desktop-linux --require-advantage
python3 scripts/benchmark.py apple --against colima --require-advantage
```

Cross-engine comparisons use only the same disposable workload. List output depends on local state. Use a quiet dedicated Mac, record OS and runtime versions, use the same CPU and memory settings, and repeat on several fresh sessions before drawing conclusions. Both engines must be running. Use --pairs 101 for longer samples.

## Measurement boundaries

Each pair randomizes execution order with a fixed seed. The meter starts the clock immediately before spawning the client and stops after it exits. wait4 provides user plus system CPU time and peak resident memory for the measured process as reported by the OS. A tiny compiled helper keeps Python's resident set out of the child measurement. Extremely short jobs can have below-resolution samples. These cannot count as proof of an advantage. Median ratios use an exact binomial order-statistic bound assuming independent pairs. A ratio upper bound of 0.80 or lower passes the advantage check. The p95 is descriptive. The confidence level is per metric.

These measurements exclude persistent daemons and VM CPU and memory. They do not measure idle power, disk throughput, uncached pulls or throughput under load. A claim about the entire runtime needs separate host-level measurements on real Macs. No such claim has been validated.

## Native ID listing

On every Linux CI run a dedicated check requires the native ID operation to beat direct Docker by 20% on all three metrics. The check starts a disposable Alpine service, compares nonempty output byte-for-byte, then measures 31 randomized pairs against the same socket. Reproduce with a stable running container and `python3 scripts/benchmark.py ids --socket /var/run/docker.sock --require-advantage`. This check covers ID listing alone. A win says nothing about container startup or VM overhead.

Native row listing also has a 20% gate. Run `python3 scripts/benchmark.py rows --socket /var/run/docker.sock --require-advantage`. The direct command selects the same four fields with Docker's format option. Only whitespace between columns is normalized before comparing the output on a stable fixture. CI then creates a stopped container and checks that both native commands include it when requested.
