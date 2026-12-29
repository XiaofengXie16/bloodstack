# Heavy workload compatibility checks

These checks exercise [OrbStack's published August 2023 workloads](https://docs.orbstack.dev/benchmarks) on a disposable Linux host managed by BloodStack. Docker Engine, BuildKit, Compose and QEMU inside the VM do the application work. OrbStack supplies tooling to prepare the boot archive. The VM has its own Docker daemon and receives no Docker socket or host credentials.

## Run on the development Mac

From the repository root with a compatible Apple Silicon Linux kernel, local OrbStack and Xcode installed, run the following commands. Use a clean benchmark directory and allow space for a 96 GiB sparse guest disk. The launcher requests 8 CPUs and 12 GiB of memory.

```sh
sh runtime/build.sh
python3 runtime/heavy/sources.py
sh runtime/heavy/prepare.sh
python3 runtime/heavy/run.py >runtime/build/heavy/run.log 2>&1
```

The guest receives read-only source directories and outbound networking. It boots from a fresh ext4 filesystem. The VM and guest disk are disposable. Keep the console log for evidence. Built images inside this VM disappear at shutdown. The launcher only accepts a successful guest completion marker and process exit.

## Interpretation

- [PostHog](https://github.com/PostHog/posthog/blob/42f4d6bbe1817666f5233ed03373103eefb1c71e/production.Dockerfile) uses the upstream production Dockerfile on ARM64 and AMD64 in sequence. A failed original build triggers a separately labeled compatibility attempt. The latter replaces Debian Bullseye apt sources with archive.debian.org and keeps signature checking enabled. Success on this retry does not turn a failed original run green.
- [Open edX devstack](https://github.com/openedx-unsupported/devstack/tree/48096774f246461884af715707b200117027f72e) runs make pull and checks out service repositories before make dev.provision. These services and image tags can change independently of the pinned devstack commit. Pulling the images alone does not constitute provisioning.
- This is a feasibility run. Publish comparative timings only after successful repeated runs with equivalent inputs, cache state, resource allocations and validation on both engines. Record all resolved service revisions and image digests.

## Grafana 11.5.1

The additional platform workload uses [Grafana at 598e0338](https://github.com/grafana/grafana/blob/598e0338d5374d6bc404b02a58094132c5eeceb8/Dockerfile). The production build compiles the JavaScript application and Go binaries from source. Both engines use grafana.sh, with ARM64 browser and server stages, local Node headers, Python setuptools for node-gyp, immutable Yarn resolution and optional Bingo tool installation disabled. Docker layer caching is disabled. Registry, module and network conditions still affect elapsed time.

After preparing sources and the boot archive, run each command separately from the repository root.

```sh
python3 runtime/heavy/run.py --suite grafana >runtime/build/heavy/bs-grafana.log 2>&1
sh runtime/heavy/orb-grafana.sh >runtime/build/heavy/orb-grafana.log 2>&1
```

BloodStack uses 8 CPUs and 16 GiB for Grafana. Check the OrbStack VM allocation separately. The timer covers docker build through local image export. Source transfer to the guest, VM boot, image inspection and health checks are outside the timer. Require a successful process exit and PASS grafana after checking the database and login HTML. The OrbStack run creates a temporary image and container, binds a random loopback port and leaves build cache in the local engine.

Use --suite arm64 or --suite amd64 for one PostHog architecture, or --suite edx for devstack. The default all covers the historical workloads only. The AMD64 compatibility retry builds browser assets on ARM64 and retains AMD64 for the remaining stages. A successful retry still gives a nonzero suite exit when the original Dockerfile failed.
