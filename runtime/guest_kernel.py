"""Pick the guest kernel and its memory settings."""
import os
from pathlib import Path

TUNED = Path(__file__).resolve().parent / "build/kernel/Image"
APPLE = Path.home() / "Library/Application Support/com.apple.container/kernels/default.kernel-arm64"
# Fault anonymous memory in 16-64 KiB folios. Kernels without multi-size THP ignore this.
FOLIOS = "thp_anon=16K,32K,64K:always"


def select(env):
    """Return the kernel path and an environment with default guest arguments."""
    env = dict(env)
    chosen = env.get("BS_KERNEL")
    path = Path(chosen) if chosen else TUNED if TUNED.is_file() else APPLE
    env.setdefault("BS_KERNEL_ARGS", FOLIOS)
    return path, env


def host_resources():
    """All logical CPUs and half of physical memory, in MiB. Guest memory is allocated lazily."""
    memory = os.sysconf("SC_PHYS_PAGES") * os.sysconf("SC_PAGE_SIZE") // 2 >> 20
    return str(os.cpu_count() or 4), str(max(2048, memory))
