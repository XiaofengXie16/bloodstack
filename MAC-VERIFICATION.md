# Mac verification — 2026-12-29

Tested revision: `ddff2376071bf9897af8e1599ffc934c107a3da1`.

The full Mac integration coordinator passed on this development Mac. This is a local functional verification, not production release approval.

## Environment

- macOS: 27.4
- hardware: MacBookPro18,2
- blood: blood 0.0.26 (#26b18274, store vintage #33f2e756)
- apple: container CLI version 1.8.0 (build: release, commit: unspeci)
- orbstack: 2.2.5
- compose: 5.5.0
- docker: 29.8.2 / 29.8.2

## Integration results

| Check | Result | Seconds |
|---|---|---:|
| build and checks | passed | 0.63 |
| process failures | passed | 10.45 |
| socket failures | passed | 3.18 |
| apple lifecycle 1 | passed | 21.05 |
| apple lifecycle 2 | passed | 18.46 |
| orb lifecycle 1 | passed | 22.19 |
| orb lifecycle 2 | passed | 22.09 |
| OrbStack Compose | passed | 3.98 |
| native ids | passed | 0.01 |
| native list | passed | 0.0 |

The test verified both engines twice, container exit status, argument boundaries, exec/logs, storage across stop/start, removal, Compose DNS, read-only bind mounts, loopback forwarding and teardown. The Docker context remained `orbstack`. Compiler/lint/unit/routing, process-failure and malformed-socket checks passed. Five coordinator unit tests also passed.

## Client benchmarks

Medians from 31 randomized pairs per real case (plus three warmups). Native ID and row listing matched Docker output on the same running Alpine fixture. All overhead budgets passed; native listings also passed the 20% improvement gate for elapsed time, CPU time and peak client RSS.

| Case | Direct elapsed ms | BloodStack elapsed ms | Direct CPU ms | BloodStack CPU ms | Direct peak MiB | BloodStack peak MiB |
|---|---:|---:|---:|---:|---:|---:|
| Native IDs | 22.675 | 4.441 | 22.722 | 1.765 | 42.938 | 1.969 |
| Native rows | 22.685 | 4.398 | 22.703 | 1.750 | 43.141 | 1.969 |
| orb list | 22.880 | 25.141 | 23.130 | 24.800 | 43.141 | 43.203 |
| orb run | 305.201 | 310.887 | 45.368 | 49.675 | 43.641 | 43.703 |
| apple list | 13.892 | 16.036 | 12.305 | 14.071 | 25.797 | 25.797 |
| apple run | 844.983 | 843.839 | 42.834 | 44.334 | 29.438 | 29.422 |

The no-op wrapper test (101 pairs) passed its budgets with 2.389 ms median added elapsed time. Routed commands add client overhead; native listing is the measured performance improvement. These are single-session measurements, not whole-runtime comparisons.

The isolated Docker contract test also passed with `COMPOSE_PLUGIN` pointing to the installed OrbStack Compose plugin. `CHECK_COMPOSE=1` alone cannot find this user-local plugin after the test intentionally isolates Docker configuration.

## Scope and remaining work

- This is one development Mac, not an isolated release lab. Other applications were running.
- Images were downloaded as needed; cold and cached runs were not controlled across all cases.
- No signing, notarization, second-Mac install/rollback, sleep/resume, low-disk or backend-interruption testing was performed.
- Latest hosted Linux CI passed; the macOS job was cancelled. Native build and live tests above were run locally.
- Client measurements exclude persistent engines and VM CPU and memory. Native listing improvements do not imply faster image builds or container startup.

Raw local integration evidence: [checks.json](../bloodstack-results/2026-12-29/checks.json). Benchmark samples are stored beside it.
