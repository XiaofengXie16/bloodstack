# Guest kernel

`sh runtime/kernel/build.sh` downloads Linux 6.18.56 from kernel.org, checks its SHA-256, applies `patches/`, merges `tuned.config` over the installed Apple Container kernel's configuration and compiles in a disposable OrbStack container. The result is `runtime/build/kernel/Image`. The launchers use it automatically and fall back to the Apple Container kernel. Set `BS_KERNEL` to choose another. See [what the changes do](../engine/README.md#kernel).

The files in `patches/` are derived from Linux and licensed under GPL-2.0-only, unlike the rest of this repository. Anyone distributing a built kernel must also meet that license's source requirements.
