# Performance verification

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
