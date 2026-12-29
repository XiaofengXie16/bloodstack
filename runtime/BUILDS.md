# Building the blog on Apple Silicon

This benchmark times the existing xiaofeng-blog production command, including static rendering, CSS and JavaScript bundling, compression, type checking and compilation to a Linux executable. The source is a temporary copy of the local checkout. [OrbStack's benchmark methodology](https://docs.orbstack.dev/benchmarks) motivated testing a full application. Its historical PostHog image and Open edX provisioning workloads require features outside the current VM service.

## Reproduce from the BloodStack root

Build the CLI and VM as described in [the runtime guide](README.md). Start OrbStack and prepare the Linux arm64 image.

```sh
docker --context orbstack pull oven/bun:1.5.0-slim
python3 runtime/image.py oven/bun:1.5.0-slim
BS_CPUS=10 BS_MEMORY_MIB=2048 BS_SNAPSHOT_DEPS=1 BS_STAGE=1 BS_MATCH_STORAGE=1 python3 runtime/build_bench.py ../xiaofeng-blog
```

The script installs the frozen dependencies once with lifecycle scripts disabled. Each timed run includes a fresh job, source staging when enabled, bun run build and writing output to the Mac. The executable must pass --verify. The public and compressed trees must match the first build byte for byte by relative path. The binary itself is checked for behavior. Verification and cleanup are outside the timer.

Docker uses CPU quotas and memory limits per container. BloodStack allocates those resources to its entire VM. Image download, preparation, initial dependency installation and service startup are separate. One warmup per engine precedes randomized paired trials. One development Mac was used. Times below are medians in seconds.

## Matched build comparison

BloodStack finished first in 11 of 11 measured pairs. Median elapsed time was 1.332 seconds against 1.573 seconds for OrbStack, a 15.3% reduction. [Raw measurements](build-results.json) include the tuning runs and final comparison. All completed sets have identical source, public asset and compressed asset hashes. Each executable verified 60 embedded files, including 24 precompressed files.

Both sides used 10 CPUs, 2 GiB, the same Bun 1.5.0 image, the same staging script and a 384 MiB tmpfs work directory. BloodStack held read-only dependencies in tmpfs. OrbStack used a read-only Docker volume populated before timing. The BloodStack VM took 3.457 seconds to start including its dependency snapshot. Populating the Docker volume took 1.146 seconds with OrbStack already running. At the measured medians the setup difference takes about ten builds to recover. This result covers repeated application builds on one Mac. It does not measure Docker image creation, first-install speed or other applications.

## Tuning runs

| Configuration | BloodStack | OrbStack | BloodStack startup |
|---|---:|---:|---:|
| 1 CPU, 1 GiB, host tree | 5.549 | 5.481 | 0.620 |
| 4 CPUs, 2 GiB, host tree | 2.908 | 2.047 | 0.836 |
| 4 CPUs, 2 GiB, dependency snapshot | 2.455 | 2.146 | 3.871 |
| 10 CPUs, 2 GiB, dependency snapshot | 2.019 | 1.874 | 3.963 |
| 10 CPUs, 2 GiB, snapshot and staged source | 1.528 | 1.860 | 3.897 |

In these five-pair runs OrbStack used a normal host bind mount. BloodStack only pulled ahead after moving the build into guest memory. The snapshot copies node_modules once, then stage-bun.sh copies source into a clean /project per invocation and exports the compiled tree back to the host. Refresh the snapshot after dependency changes. The 10-CPU configuration uses all logical CPUs on this Mac. It is an opt-in performance setting.

An early build under a different guest path generated different public assets and was discarded. The benchmark now uses /project for both engines. Two attempts at the matched comparison stopped early. Diagnostics on the second showed OrbStack still saw the previous output directory after host cleanup. Each staged export now has a unique destination.
