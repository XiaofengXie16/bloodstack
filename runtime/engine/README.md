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

| Seconds until the image can run, median of 5 alternating rounds | this engine | OrbStack `docker build` |
|---|---:|---:|
| small edit, project with 493 MB of dependencies | 1.64 | 1.38 |
| 72 MB file changed | 1.86 | 1.85 |
| 493 MB layer changed | 4.42 | 5.24 |
| JavaScript application, one source edit | 2.81 | 3.35 |

`DOCKER_HOST` applies only to the shell where you set it. If you selected another builder with `BUILDX_BUILDER`, unset it, or the build goes there.

## Behavior

- **Storage.** Images, containers and volumes live in `~/.bloodstack/data.raw`, a sparse disk that shrinks when data is deleted. The guest formats it only when it is blank. Deleting it deletes every volume.
- **Files.** Your home folder is shared with the guest **read and write** at the same path. Set `BS_SHARE` to share a smaller folder. Paths outside it cannot be bind mounted.
- **Ports.** Published TCP ports listen on 127.0.0.1 only. UDP publishing is not forwarded to the Mac.
- **Sleep.** After 300 seconds with no running container and no connected client, the VM shuts down. The next Docker command starts it again. Set `BS_IDLE_SECONDS`, or 0 to disable.
- **Memory.** The VM may use up to half of the Mac's memory (`BS_MEMORY_MIB`). While it is awake it keeps what it has touched, because Virtualization.framework did not return ballooned pages to macOS in our tests. OrbStack is much better at this.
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
python3 runtime/engine/coherence.py     # 400 edits from both sides
python3 runtime/engine/compare.py       # against OrbStack
```
