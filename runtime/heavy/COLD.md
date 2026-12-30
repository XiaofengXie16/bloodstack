# Dockerfile builds on Apple Silicon

Builds reuse a persistent BuildKit store by default. Use `--cold` or `BS_COLD=1` to start empty and discard everything, as all benchmarks here do. The store is a sparse disk in `~/Library/Caches/bloodstack/buildkit`, collected at about 50 GB. Delete that folder while no build runs to clear it. A second concurrent build runs cold. If you build often, the [Docker engine](../engine/README.md) avoids VM startup too.

BuildKit runs in a new Linux VM for each invocation. The source directory is mounted read-only. BuildKit reads the supplied Dockerfile and applies its ignore rules. A temporary writable share receives a Docker image archive. The CLI publishes the archive only after a successful guest exit and refuses to overwrite an existing file.

## Setup

Build the Blood CLI at the repository root. Use Python 3.10 or newer, Xcode Command Line Tools and an ARM64 Linux kernel as described in the [VM guide](../README.md). Preparation uses local OrbStack once to package the pinned BuildKit tools and ext4 utilities. Individual builds run independently of OrbStack.

```sh
sh runtime/build.sh
sh runtime/heavy/prepare-builder.sh
export PATH="$PWD/runtime:$PATH"
./bloodstack vm build /path/to/app --tag demo:local --output /tmp/demo.tar
docker --context orbstack load -i /tmp/demo.tar
```

Use -f for a Dockerfile relative to the context. Repeat --build-arg NAME=VALUE for ordinary values. Do not put secrets in build arguments. Only build trusted projects. The guest has outbound network access and can read the context. No host Docker socket or registry credentials are supplied. This implementation targets Linux ARM64 with public base images. It does not implement Compose, external secrets, SSH forwarding or multi-platform export.

The default is every CPU, half of the memory and a 96 GiB sparse disk. BS_CPUS and BS_MEMORY_MIB override the first two. With `--cold`, build layers, compiler caches, downloaded dependencies and cache mounts start empty. The prepared builder tools and kernel are excluded from build time. No application-specific rewrites or dependency substitutions are applied.

## Verification

Run `sh runtime/heavy/test-builder.sh` for a registry-free test. Use `python3 runtime/heavy/cold_compare.py /path/to/app --pairs 3` for alternating fresh builds. Optionally append `--verify /path/inside/image args...` to execute an application check without networking. The comparison creates temporary builders and loads both archives into local OrbStack for verification, then removes the temporary tags. Each timed interval includes builder creation through image archive export. BloodStack also shuts down its guest before returning. OrbStack is already running and its temporary Buildx builder is removed after timing. The comparison measures fresh build environments, not the default shared OrbStack builder. Registry and network conditions remain uncontrolled.

## Local measurements

The JavaScript test used an archive of xiaofeng-blog commit 1f40501209b5e34307602ef1293861fcd5ccbf8. The unchanged multi-stage Dockerfile pulls Bun and Debian, installs dependencies from the lockfile, builds the React assets, compiles the HTTP server and packages the binary. Each engine used 10 CPUs and about 16 GiB. The OrbStack allocation covers its entire running VM. All 12 images across both sets passed /app/blog --verify with networking disabled, including 60 embedded files, 24 precompressed files, routes, feeds and API validation.

| Three pairs per set | BloodStack median | OrbStack median |
|---|---:|---:|
| [Initial standalone BuildKit](js-first.json) | 20.504 s | 16.322 s |
| [After guest network change](js-cold.json) | 18.157 s | 16.734 s |

BloodStack lost all three pairs in the second set. Resolving the Dockerfile frontend took 2.8, 2.8 and 2.6 seconds versus 0.8, 1.0 and 0.9 seconds on OrbStack. This step includes registry communication. The measurements do not establish that DNS alone caused the delay. BuildKit, the registry, the host and network are shared dependencies. This small sample cannot establish a general performance lead.

```sh
BS_CPUS=10 BS_MEMORY_MIB=16039 python3 runtime/heavy/cold_compare.py /path/to/clean-checkout --pairs 3 --verify /app/blog --verify
```

## Cold build experiments

The [follow-up study](lab/README.md) covers the TCP resolver change and two opt-in build settings. The earlier measurements above predate these changes. The current default uses TCP for builder lookups and keeps Dockerfile steps on the previous resolver policy. Set BS_BUILDER_DNS=udp to restore the old behavior on networks that block TCP DNS.

- BS_GZIP_LEVEL=1 trades a larger Docker archive for faster compression of new layers. Levels 1 through 9 are accepted. Omitting this variable preserves BuildKit's compression default.
- BS_PACK_CONTEXT=1 snapshots the entire context into tar and extracts it onto the disposable Linux disk before the build. Use only on clean trusted trees. Files excluded by .dockerignore also cross the VM boundary, although BuildKit still applies ignore rules to the build. This can add disk use and time on projects with large dependency folders. Extended attributes and macOS metadata are omitted. The default remains direct read-only file sharing.

```sh
BS_GZIP_LEVEL=1 BS_PACK_CONTEXT=1 ./bloodstack vm build /path/to/clean-app --output /tmp/app.tar
```

See the [large application study](lab/LARGE.md) for the Grafana controls and profiling instructions, and the [transfer study](lab/PULLS.md) for the experimental prefetch helper. BS_PROFILE_BUILD=1 prints five-second guest counters. Capture one build in a log, then run `python3 runtime/heavy/build_profile.py build.log`.
