# BloodStack VM service

Use this preview for short, trusted, noninteractive Linux commands on Apple Silicon. The Blood CLI uses a native Swift client for run and stop. A Python service handles requests over a local Unix socket. A Swift process owns a Linux VM. By default Alpine uses one vCPU and 512 MiB. Imported images default to 1 GiB. Set BS_CPUS and BS_MEMORY_MIB when starting the service to override these limits. Each command runs as PID 1 with new mount, PID, UTS, IPC and user namespaces. Offline jobs also have their own network namespace. A fresh OverlayFS upper layer lives on tmpfs. The job exits and its mounts disappear before the service returns its response. Jobs share the kernel and execute one at a time.

## Run locally

From the repository root, build the Blood CLI with Blood 0.0.26. Use Python 3.9+, Xcode command line tools and the arm64 kernel described below. The preparation step uses OrbStack once. The service runs independently thereafter.

```sh
scripts/check.sh
sh runtime/build.sh
sh runtime/prepare.sh
export PATH="$PWD/runtime:$PATH"
./bloodstack vm serve
```

Wait for READY. From a second terminal at the repository root run

```sh
export PATH="$PWD/runtime:$PATH"
./bloodstack vm run uname -a
./bloodstack vm run sh -c 'echo hello >/tmp/example && cat /tmp/example'
./bloodstack vm run test ! -e /tmp/example
./bloodstack vm stop
```

The default socket is runtime/build/engine.sock. Set BS_SOCKET in both terminals for a shorter path or a separate service. Use a private directory. Rebuild the initramfs when init or serve changes.

By default the guest runs Alpine offline without host mounts. It lacks the sandboxing and resource controls needed for untrusted code. Commands have a 20-second deadline. A timeout terminates the service. Encoded requests are limited to 4 KiB, with about 6 MiB of buffered data per output stream. The standalone boot mode below has separate limits.

## Build applications

See [production build results](BUILDS.md) for the full Bun benchmark and reproduction commands.

Use `python3 runtime/image.py oven/bun:1.5.0-slim` after pulling that image into OrbStack. Start the service with `./bloodstack vm serve --image oven/bun:1.5.0-slim --project-rw /path/to/build-copy`. Run `./bloodstack vm run bun --version` from a second terminal. Reimport after changing the local image. The importer exports the image filesystem through Docker and requires a trusted Linux arm64 image with /bin/sh. Dockerfile execution, image entrypoints, default users, working directories, volumes and image environment variables are outside this implementation.

Use `--project-rw` only when jobs should be able to modify the selected directory on macOS. Use `--network` for outbound NAT and DNS. Networked jobs share the guest network namespace. No inbound port publishing is configured. Restart the service to change these settings.

With `BS_SNAPSHOT_DEPS=1`, the service copies an existing Linux node_modules tree into a 768 MiB tmpfs at startup and mounts it read-only for jobs. Recreate the service whenever dependencies change. With `BS_STAGE=1` as well, imported images use /host for the writable project and /project for an empty 384 MiB tmpfs per job with the dependency snapshot mounted under it. Only outputs explicitly copied back to /host persist.

## Work with local source

Start the service with `./bloodstack vm serve --project "$PWD"` to share the selected directory through VirtioFS. Every job in that service starts in `/project` and can read the entire directory, including hidden files. Use a folder containing only the files you intend to share. Stop and restart the service to switch projects. Without this option the guest has no shared host directory.

From a second terminal with the same PATH, try `./bloodstack vm run sh -n test.sh` in this checkout. Host edits appear in subsequent jobs. Write temporary outputs under /tmp. Tools that need a writable source tree can copy the project into /tmp within a single job.

Run `python3 runtime/project_test.py` to reproduce the edit benchmark. It alternates direct writes and atomic file replacements in a temporary project with a space in its path. Both engines must reject a write, pass shell syntax checks, execute the edited script and return the host-verified digest of all five files. Timings start after the host edit and checksum calculation. They include invoking the client, creating the job, reading and running files, and teardown. The project is attached at service startup on BloodStack and with each docker run on OrbStack.

Across 21 randomized rounds the [native client](project.json) took 20.9 ms at the median against 169.7 ms for OrbStack. The [earlier Python client](project-python.json) measured 55.7 ms against 185.0 ms in a separate run. The native run took 443 ms to start the project service before the first command. These small shell checks measure the full short-job workflow. They do not isolate filesystem throughput.

## Compare running engines

Run `python3 runtime/verify.py` with OrbStack running after building all three components. It uses a private socket, measures five boots, checks job isolation and output, runs the Blood CLI against Docker CLI on OrbStack and shuts down its VM. The harness checks the BusyBox digest, output and exit codes. It excludes one warmup per engine and measures 21 randomized rounds per workload. Timings include process launch and job cleanup. VM boot and image preparation are separate from per-job timings.

### Native client results

[Native client samples](service-native.json) from the same Mac. The following medians include a fresh job on each running engine. The median across five VM starts without a project was 369 ms.

| Workload | BloodStack VM | OrbStack | OrbStack with /tmp on tmpfs |
|---|---:|---:|---:|
| Run true and exit | 18.6 ms | 177.4 ms | — |
| Compress 16 MiB of zeros and hash output | 159.8 ms | 340.2 ms | — |
| Write and read 8,000 small files and hash contents | 104.7 ms | 396.6 ms | 249.4 ms |

### Earlier Python client results

[Raw samples](service.json) from one Apple Silicon Mac. Values are medians in milliseconds. Each invocation starts a new job. Docker uses the orbstack context with networking disabled, a one-CPU quota and 512 MiB memory limit. BloodStack allocates one CPU and 512 MiB to the entire VM.

| Workload | BloodStack VM | OrbStack | OrbStack with /tmp on tmpfs |
|---|---:|---:|---:|
| Run true and exit | 56.1 | 203.8 | — |
| Compress 16 MiB of zeros and hash output | 184.7 | 353.0 | — |
| Write and read 8,000 small files and hash contents | 131.3 | 401.9 | 255.7 |

The BloodStack service finished first in all 21 rounds of each comparison. Median time to READY was 379.4 ms across five starts. If OrbStack is already running and BloodStack is stopped, the estimated cost of starting BloodStack and running one trivial command is 436 ms. Three consecutive trivial commands recover the startup cost at these medians, excluding service shutdown. Keeping a VM running also consumes host resources between jobs.

These results cover short offline commands. They include a fixed per-command saving of roughly 148 ms on the trivial job. They do not establish higher sustained CPU throughput, better host filesystem access, faster image builds, lower battery use or Docker compatibility. The archive and service scripts use the same Alpine image prepared before measurement.

## Original fresh Linux VM experiment

This standalone Swift executable uses Apple's Virtualization framework to boot a fresh Linux guest per command. Each VM gets one virtual CPU, 512 MiB RAM, a console and entropy. The Alpine filesystem lives in RAM and disappears on shutdown. No engine handles command execution. The standalone executable remains available for measuring the cost of a fresh boot.

## Reproduce on Apple Silicon

Without a [tuned kernel](engine/README.md#kernel), the launchers use the Apple Container arm64 kernel already installed on this machine. Use that one here, or set BS_KERNEL to a trusted compatible Linux Image. Preparing the initramfs requires a running local OrbStack context and Alpine 3.22. Run from the repository root.

```sh
sh runtime/build.sh
sh runtime/prepare.sh
export BS_KERNEL="$HOME/Library/Application Support/com.apple.container/kernels/default.kernel-arm64"
BS_PROFILE=1 runtime/build/boot "$BS_KERNEL" runtime/build/root.cpio cat /proc/uptime
python3 runtime/compare.py
```

The build uses an ad hoc signature with the virtualization entitlement. The preparation step uses the local Alpine image to assemble a selected root filesystem. Rebuild the archive after editing init. The executable can run with OrbStack stopped once prepared. The comparison requires OrbStack.

Use trusted, short, noninteractive test commands only. The guest runs as root. Command arguments are encoded on the kernel command line and can appear in guest logs. Keep secrets out. The encoded payload limit is 1,500 bytes. The console combines stdout and stderr, buffers the final 64 bytes and carries the guest exit status. A trusted guest is required because this status can be spoofed. A missing status returns 125 and a 20 second timeout returns 124. There is no host mount, network device, persistent storage, OCI configuration handling or Docker API.

## First local measurements

Median wall time in milliseconds from process launch through exit. Each case used one warmup per engine followed by 11 pairs in randomized order. Both sides used cached Alpine 3.22 and the same BusyBox binary. The harness checked argument boundaries, exit status and matching output. [Raw samples](baseline.json) record the initial run. New runs write build/results.json.

| Workload | OrbStack | OrbStack with tmpfs | Fresh VM |
|---|---:|---:|---:|
| Run true and exit | 215 | — | 361 |
| Compress 16 MiB of zeros and hash output | 349 | — | 490 |
| Create and read 8,000 small files and hash contents | 436 | 257 | 426 |

OrbStack ran with networking disabled, a one CPU quota and a 512 MiB memory limit. These limits differ from a dedicated vCPU and VM memory allocation. The tmpfs comparison placed the test directory in RAM. The default OrbStack filesystem had different persistence semantics. The file result gives no evidence of a storage advantage over tmpfs. This run measures disposable tasks, excluding image preparation, host bind mounts, sustained services, idle costs and builds.

In a separate profiled run, configuration finished at 2.5 ms, the framework reported startup at 133 ms, console output arrived at 348 ms and shutdown completed at 365 ms. Guest uptime was 80 ms. Host and guest clocks have different origins. These timestamps do not isolate firmware, scheduler or console costs. The next experiment should separate VM startup from workload time and preserve a fresh writable filesystem and process isolation per job.
