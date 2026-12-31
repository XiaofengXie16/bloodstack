# BloodStack Docker engine

A Docker Engine in one Linux VM on Apple Silicon. Use it with the normal `docker` and Compose clients.

```sh
sh runtime/build.sh
sh runtime/heavy/prepare.sh     # once, uses OrbStack to assemble the guest
sh runtime/kernel/build.sh      # once, builds the tuned kernel
sh runtime/engine/build.sh
export PATH="$PWD/runtime:$PATH"
./bloodstack vm up
export DOCKER_HOST=unix://$HOME/.bloodstack/docker.sock
docker run --rm alpine:3.22 uname -a
./bloodstack vm status
./bloodstack vm down
```

Your default Docker context is never changed.

## Building images to run here

If you want to run an image next, build it in this engine with the normal client:

```sh
export DOCKER_HOST=unix://$HOME/.bloodstack/docker.sock
docker build -t app:dev .
docker run --rm app:dev
```

BuildKit inside the engine puts the layers straight into its images. Nothing is compressed, written as an archive or loaded. Use `./bloodstack vm build` when you need an archive file. Loading that archive here takes 0.6 to 8 seconds more, depending on how much changed.

The engine and `vm build` have separate build caches. The first build here repeats every step, even if `vm build` has just done them.

| Seconds until the image can run, median of 10 alternating rounds | this engine | OrbStack `docker build` |
|---|---:|---:|
| small edit, project with 480 MB of dependencies | 0.20 | 0.54 |
| 72 MB file changed | 0.57 | 0.88 |
| 300 of 30,000 files changed | 2.63 | 3.39 |
| 480 MB layer changed | 2.92 | 3.07 |
| four builds at once, 150 MB changed in each | 2.76 | 3.02 |
| JavaScript application, one source edit | 1.99 | 2.76 |
| the same application, every step repeated (9 rounds) | 6.35 | 6.17 |

Measured on an M1 Max with 10 CPUs, macOS 27.4 and Docker 29.8.2 in OrbStack. The last row is a tie: its rounds took 5.6 to 6.8 and 6.0 to 6.6 seconds, and most of that is the application's own steps.

**Images from older versions.** Versions before this one wrote layers that need another overlayfs setting, which makes Docker wait for the next full second before it stores a layer. The engine searches its disk for such layers when a new version starts for the first time, and while there are any at each start. It keeps the old setting as long as it finds one, so nothing is damaged, but builds stay up to a second slower. To get the times above, remove the old containers and images, for example with `docker --host unix://$HOME/.bloodstack/docker.sock system prune -a`, and restart the engine. Name the socket: without it the command deletes from whichever engine your Docker client is set to, which may be OrbStack. Named volumes stay, unless a Docker inside a container kept its layers there.

**Changing owners.** `chown -R` or `chmod -R` on files from an earlier layer copies their content, as in other Docker installations. For 500 MB that takes about 2 seconds. Use `COPY --chown` where you can.

`DOCKER_HOST` applies only to the shell where you set it. If you selected another builder with `BUILDX_BUILDER`, unset it, or the build goes there.

## Behavior

- **Storage.** Images, containers and volumes live in `~/.bloodstack/data.raw`, a sparse disk that shrinks when data is deleted. The guest formats it only when it is blank. Deleting it deletes every volume.
- **Files.** Your home folder is shared with the guest **read and write** at the same path. Set `BS_SHARE` to share a smaller folder. Paths outside it cannot be bind mounted.
- **Ports.** Published TCP ports listen on 127.0.0.1 only. UDP publishing is not forwarded to the Mac.
- **Sleep.** After 300 seconds with no running container and no connected client, the VM shuts down. The next Docker command starts it again. Set `BS_IDLE_SECONDS`, or 0 to disable.
- **Memory.** The VM may use up to half of the Mac's memory (`BS_MEMORY_MIB`). While it is awake it keeps what it has touched, and Activity Monitor shows that full size even after containers free their memory. A memory balloon did not help in our tests: macOS learned about the pages, but kept and compressed their old contents. Only shutting the VM down returns the memory. OrbStack is much better at this.
- **amd64.** Images run through Rosetta if macOS has it installed, otherwise QEMU.

Anyone who can open the socket can read and change the shared folder. It is only accessible to your user.

## Kernel

`runtime/kernel` applies a small patch and config change to Linux 6.18.56.

- Anonymous memory is allocated in 16 to 64 KiB folios.
- virtiofs callers poll for up to 60 µs before sleeping, which avoids an interrupt and two wakeups per operation. Set `virtiofs.poll_us=0` in `BS_KERNEL_ARGS` to disable.
- Closing a read-only file no longer sends a flush, and writes no longer query an attribute macOS never sets.
- Cached file pages survive reopening when size, mtime and ctime are unchanged on the Mac.
- Files replaced by rename on the Mac reopen correctly. Without this, containers saw them as missing.

## Checks

```sh
sh runtime/engine/test.sh --restart     # Compose, ports, volumes, streams, amd64
python3 runtime/engine/test_ports.py --restart   # difficult connections, sleep and wake. No other containers may run
python3 runtime/engine/test_address.py  # the VM keeps its network address, also after the Mac slept
BS_HOME=/tmp/bs-layers python3 runtime/engine/test_layers.py   # storing layers, and layers of older versions. Uses its own engine
python3 runtime/engine/coherence.py     # 400 edits from both sides
python3 runtime/engine/compare.py       # against OrbStack
```
