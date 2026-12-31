# Dockerfile builds on Apple Silicon

Builds share one BuildKit daemon in one Linux VM. The first build starts it, builds that run at the same time join it, and it shuts down after 120 seconds without a build. Identical steps run once and every build finds the others' cache. Use `--cold` or `BS_COLD=1` for a private VM with an empty store that is discarded, as all cold benchmarks here do.

For shared builds, Docker's `docker-buildx` client runs on the Mac and must be installed, for example with OrbStack. It reads the project directly from the Mac's disk, applies the Dockerfile's ignore rules and sends only files that changed since the last build of the same folder. It receives the layers that changed. The CLI publishes an archive only after a successful build and refuses to overwrite an existing file.

### The archive

The result is a complete Docker archive that is also an OCI layout. Only new layers leave the VM. The Mac takes them straight from BuildKit's store by their digest and compresses them while they arrive. If anything is missing, wrong or silent for 5 seconds, BuildKit's own export sends them instead. The export is also used when the final stage has only `COPY --link` or metadata on top of a base image, because BuildKit then leaves the base layers in the registry, and for images with `SOURCE_DATE_EPOCH`. The Mac compresses them with gzip on all cores, at `BS_GZIP_LEVEL` or 6, and compresses equal content only once, also when a layer below it changed. Layers of a base image stay as the registry sent them. The image ID in Docker's own store covers uncompressed layers, so it does not depend on who compressed them. The digest of the manifest does.

New layers stay in `layers` in the cache folder, uncompressed and compressed, up to 10 GB. The ones unused for the longest time go first. The layers of the last build stay even if they need more. The digest of every file is checked each time it goes into an archive, and a damaged or missing one is made again. The store in the VM holds new layers uncompressed too, within its own limit. You can delete the folder when no build is running.

Without the shared builder, BuildKit compresses and writes the whole archive in the VM. It also turns base layers with another compression into gzip, unless the build is cold.

### The shared builder

- **Store.** A sparse disk in `~/Library/Caches/bloodstack/buildkit`, or `BS_CACHE_DIR`, collected at about 50 GB. To clear it, run `python3 runtime/heavy/shared.py stop` and delete the folder.
- **Idle time.** `BS_BUILDER_IDLE_SECONDS` changes how long the VM waits for another build. 0 stops it after the last build. Until then the VM keeps the memory it has touched: about 1.4 GB after small projects, 5.2 GB after a project with 29,000 files and 6.9 GB after eight builds at once. Only stopping the VM returns it to macOS, and the next build then takes as long as a build in its own VM.
- **Isolation.** No folder of the Mac is mounted in this VM. Each project folder has its own copy of its context in the store. A folder is known by its real path and its inode, so folders with equal names, a folder that was moved and a folder that was made again do not share a copy. Within one folder, BuildKit sees a file as unchanged when its size, time and permissions are equal. If a tool replaces contents and keeps all of these, use `--cold`. RUN steps get their own network and cannot reach steps of other builds. Projects do share what BuildKit always shares: equal steps and `--mount=type=cache` folders with the same id. The client gets its own empty settings folder and does not use your Docker credentials.
- **Cancel and failure.** Ctrl-C, a killed client or a failed step ends only that build.
- **Crash.** If the VM dies, its builds fail at once and the next build starts another VM. The store disk is checked at boot and written so that a cached layer never refers to files that did not reach the disk.
- **VM settings.** `BS_CPUS`, `BS_MEMORY_MIB`, `BS_KERNEL`, `BS_KERNEL_ARGS` and `BS_BUILDER_DNS` belong to the VM. A build with other values restarts an idle builder and joins a busy one with a notice.
- **Fallback.** Without `runtime/build/builder` or `docker-buildx`, and for `BS_PROFILE_BUILD=1` or `BS_PREFETCH=1`, a build uses a VM of its own with the same store. Only one VM can open the store, so it builds cold while another has it. Such a VM, like the one of `--cold`, gets a copy of the whole project folder.

The log of the VM is `builder.log` in the cache folder.

## Setup

Build the Blood CLI at the repository root. Use Python 3.10 or newer, Xcode Command Line Tools, Go for the shared builder and an ARM64 Linux kernel as described in the [VM guide](../README.md). Preparation uses local OrbStack once to package the pinned BuildKit tools and ext4 utilities. Builds run independently of OrbStack.

```sh
sh runtime/build.sh
sh runtime/heavy/prepare-builder.sh
export PATH="$PWD/runtime:$PATH"
./bloodstack vm build /path/to/app --tag demo:local --output /tmp/demo.tar
docker --context orbstack load -i /tmp/demo.tar
```

Use -f for a Dockerfile relative to the context. Repeat --build-arg NAME=VALUE for ordinary values. Do not put secrets in build arguments. Only build trusted projects. The guest has outbound network access and receives the context. No host Docker socket or registry credentials are supplied. This implementation targets Linux ARM64 with public base images. It does not implement Compose, external secrets, SSH forwarding or multi-platform export.

The default is every CPU, half of the memory and a 96 GiB sparse disk. BS_CPUS and BS_MEMORY_MIB override the first two. With `--cold`, build layers, compiler caches, downloaded dependencies and cache mounts start empty. The prepared builder tools and kernel are excluded from build time. No application-specific rewrites or dependency substitutions are applied.

## Verification

Run `sh runtime/heavy/test-builder.sh`, `python3 runtime/heavy/test_shared.py`, `python3 runtime/heavy/test_archive.py`, `python3 runtime/heavy/test_projects.py`, `python3 runtime/heavy/test_direct.py` and `python3 runtime/heavy/test_context.py` for registry-free tests. Use `python3 runtime/heavy/cold_compare.py /path/to/app --pairs 3` for alternating fresh builds. Optionally append `--verify /path/inside/image args...` to execute an application check without networking. The comparison creates temporary builders and loads both archives into local OrbStack for verification, then removes the temporary tags. Each timed interval includes builder creation through image archive export. BloodStack also shuts down its guest before returning. OrbStack is already running and its temporary Buildx builder is removed after timing. The comparison measures fresh build environments, not the default shared OrbStack builder. Registry and network conditions remain uncontrolled.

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
- For a build in its own VM, the CLI copies the whole context into an archive on the Mac, and the VM unpacks it onto its disposable disk before the build. The build stops if any file cannot be read in full, including a file that .dockerignore excludes. Excluded files also cross the VM boundary, although BuildKit still applies the ignore rules. Large dependency folders add disk use and time. Extended attributes and macOS metadata are omitted. BS_PACK_CONTEXT, which used to turn this on, no longer has an effect. Direct folder sharing was removed because macOS can refuse the VM a file that has a hard link outside the folder, and BuildKit turns a file it cannot open into an empty one without failing.

```sh
BS_GZIP_LEVEL=1 ./bloodstack vm build /path/to/clean-app --output /tmp/app.tar
```

See the [large application study](lab/LARGE.md) for the Grafana controls and profiling instructions, and the [transfer study](lab/PULLS.md) for the experimental prefetch helper. BS_PROFILE_BUILD=1 prints five-second guest counters. Capture one build in a log, then run `python3 runtime/heavy/build_profile.py build.log`.
