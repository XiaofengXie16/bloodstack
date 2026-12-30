# BloodStack

A small Blood CLI for Apple Container and OrbStack on Apple Silicon. Use one command to see both backends, choose where to run a disposable container, or launch a Compose project on OrbStack.

## Build

Use Blood 0.0.26 from [anomalyco/blood](https://github.com/anomalyco/blood/releases/tag/v0.0.26) and Xcode Command Line Tools on macOS. For Apple Container use macOS 26 or newer. Install the backends you want separately.

```sh
blood build -o bloodstack
sh test.sh
```

The tests use temporary stand-ins and need neither backend. They check argument boundaries, routing, and failures.

## Docker engine

`bloodstack vm up` starts BloodStack's own [Docker engine](runtime/engine/README.md), which works with the standard Docker and Compose clients and does not need OrbStack while running. See [how it compares with OrbStack](BENCHMARKS.md#docker-engine-against-orbstack), including where it is slower.

## Try it on a Mac

Start [Apple Container](https://github.com/apple/container) with `container system start` and open [OrbStack](https://orbstack.dev). Check that `docker context inspect orbstack` points to your local OrbStack installation.

```sh
./bloodstack ps
./bloodstack apple run alpine uname -a
./bloodstack orb run alpine uname -a
```

The run commands may download Alpine separately. Each should print a Linux kernel description and remove its container on exit. Use `apple list` or `orb list` after the command name for a single backend. Combined listing attempts both and returns the first failure.

In a trusted Compose project directory, use `./bloodstack orb compose up -d` and later `./bloodstack orb compose down`. Compose arguments go to Docker unchanged. BloodStack selects the orbstack context per invocation without changing your default.

## Scope

Experimental v0.3.0. This is a CLI frontend. Each backend manages its own VMs, images, volumes and networks. No shared storage, automatic migration or built-in image registry. Run takes an image followed by optional command arguments, with no host runtime flags. Use trusted binaries on PATH.

## Contributing

Include a regression case in test.sh for routing changes. Report your macOS, Blood and backend versions when filing runtime issues. Please remove credentials and private project details from logs.

MIT licensed. Independent of Apple and OrbStack.

## Manage a service

Choose one backend for the entire lifecycle. Replace apple with orb to run the same commands on OrbStack. Launch keeps a stopped container until you explicitly remove it.

```sh
./bloodstack apple launch demo alpine:3.22 sleep 300
./bloodstack apple exec demo uname -a
./bloodstack apple inspect demo
./bloodstack apple logs demo
./bloodstack apple stop demo
./bloodstack apple list --all
./bloodstack apple start demo
./bloodstack apple stop demo
./bloodstack apple rm demo
```

No command silently switches engines. Use explicit backend selection in scripts. Exit 2 indicates invalid arguments, 124 indicates a combined-listing timeout, 126 indicates an execution error, 127 indicates a missing executable or listing launch error, and the backend's own exit status passes through. These codes can also come from the backend. Ctrl-C or a connection failure may leave a container running. Check list --all and inspect before retrying or removing it.

For an interactive terminal, use `./bloodstack apple shell demo` while the container is running. The default is /bin/sh. Provide another path as the final argument if the image includes a different shell. Shell requires a real terminal and remains experimental until verified on macOS.

BloodStack uses POSIX execv for a single backend, preserving the original PID, file descriptors and environment. No shell parses the supplied arguments. Combined ps waits at most ten seconds per backend for its direct child and still attempts the second listing. This timeout does not apply to individual commands or backend services.

## Verification

The native build passed live Apple Container and OrbStack integration checks on one Apple Silicon Mac on December 29, 2026. See [Mac verification results](MAC-VERIFICATION.md) for versions, client benchmarks and remaining release checks.

Run `scripts/check.sh` for compiler, lint, release build and routing checks. Run `python3 scripts/process_test.py` for subprocess checks including a deliberate ten-second timeout. Run `CHECK_COMPOSE=1 python3 scripts/docker_contract.py` with Docker and a system Compose plugin to exercise the real clients against a temporary loopback HTTP server. Set COMPOSE_PLUGIN to an absolute plugin path for a user-local installation. Omit both variables to skip Compose. The test isolates Docker configuration and requires no daemon.

On a dedicated Apple Silicon test machine with both services running, use `scripts/live.sh apple` and `scripts/live.sh orb`. These commands may download Alpine, launch disposable containers and remove only their own named test containers. Set TEST_IMAGE to a trusted Alpine image digest for a reproducible run. Use a separate machine for release testing. The hosted checks do not test virtualization.

See [release criteria](RELEASE.md) before deployment.

## Development preview

The optional macOS arm64 preview contains a cross-compiled binary. It has not passed live Mac testing, Developer ID signing or notarization. Prefer a native build from reviewed source. Do not bypass macOS security prompts. If present, SHA256SUMS covers the preview executable and can detect accidental corruption with `shasum -a 256 -c SHA256SUMS` before rebuilding. It does not authenticate the publisher.

Maintainers can run `scripts/package.sh /absolute/output/directory` from a clean checkout after verification to archive tracked source. An optional second argument points to a previously built Apple Silicon binary from the same commit. Always test the archived build separately.

The Linux CI job also runs the lifecycle and Compose suites against Docker Engine using an isolated orbstack context on a disposable runner. This validates Docker behavior independently of OrbStack. On a dedicated Mac, run `scripts/compose-live.sh` with OrbStack started to verify service DNS, a read-only bind mount, loopback port forwarding and teardown. This creates an isolated project with a random name and uses a temporary directory.

## Performance

See [cold build results and reproduction commands](BENCHMARKS.md#start-here-for-cold-builds) for Grafana and JavaScript workloads, plus [CLI checks](BENCHMARKS.md#cli-and-routing-checks) for CI budgets.

## Native Docker ID listing

`./bloodstack ids --socket /absolute/path/to/docker.sock` prints the 12-character IDs of running containers, like `docker ps -q`. Use a trusted local Docker Engine socket. This read-only command sends a single Docker API v1.44 request in Blood, without invoking the Docker CLI. It ignores the default Docker context. Check the socket path with `docker context inspect orbstack` and remove the unix:// prefix. Apple Container uses a different interface.

The experimental client requires an unchunked HTTP/1.x response and closes the connection after each request. It limits the response to 8 MiB and waits up to three seconds for response data after connecting. It rejects invalid or incomplete IDs instead of returning partial output. The regular list command continues to use the backend CLI.

### Native container rows

`./bloodstack list --socket /absolute/path/to/docker.sock` prints tab-separated ID, primary name, image and state, one record per line with no heading. Append `--all` to this command or to `ids` to include stopped containers. These are raw Docker API fields. Image and name rendering can differ from Docker's display conventions for aliases and digest-only images. Native listing rejects non-printable and non-ASCII fields. Use `orb list` for Docker's standard display.

## Real Mac integration run

On a dedicated Apple Silicon Mac with macOS 26+, use a clean checkout with Blood 0.0.26, Python 3.9+, Xcode command line tools, Docker CLI and Compose. Start Apple Container and OrbStack first. The verifier expects /Applications/OrbStack.app and the default local OrbStack socket under ~/.orbstack/run. Run from the repository root.

```sh
python3 -B scripts/verify_mac.py
```

This builds the current revision, tests failure handling, runs each backend lifecycle twice, checks Compose and verifies both native listing commands. It may download Alpine and BusyBox and temporarily publish a port on loopback. It does not purge existing images, so the first run can be cached. It does not start or stop the engines. The private temporary directory printed at startup contains checks.json with versions, check results and durations. The script does not upload reports. Review the file before sharing. An interrupted or failed check must be investigated before retrying. See RELEASE.md for remaining manual checks.

## Experimental Linux VM

The experimental [VM service](runtime/README.md) boots Linux directly on Apple Silicon. Run `bloodstack vm serve` once (optionally with `--project DIR` for read-only access at /project), then use `bloodstack vm run COMMAND [ARG ...]` for short jobs. See [build benchmarks](runtime/BUILDS.md) for the Bun image, writable mounts and build setup. The service uses a separate helper on PATH. It requires a prepared image and is limited to trusted local commands. The original CLI backends are still available.

For larger applications, the [heavy workload guide](runtime/heavy/README.md) covers Grafana, PostHog and Open edX. These experiments use a separate disposable VM with its own Docker Engine and BuildKit.

Use [Dockerfile builds](runtime/heavy/COLD.md) to build a Linux ARM64 image and export it to a local tar archive. The command is `bloodstack vm build CONTEXT --output IMAGE.tar`.
