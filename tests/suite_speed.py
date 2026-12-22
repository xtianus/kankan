"""Where a test run keeps its temporary files and in which order its tests start (developer manual §1)."""
import os
import shutil
from pathlib import Path

RAM_DIR = Path("/dev/shm")
MIB = 1024 * 1024
RAM_DIR_FREE = 2048 * MIB  # a full run used 1.2 GB when it kept the files of every test
MEMORY_AVAILABLE = 4096 * MIB  # the files take memory that the tests' processes need too


def available_memory(meminfo=Path("/proc/meminfo")):
    """Bytes of memory available without swapping, 0 when unknown."""
    try:
        for line in meminfo.read_text().splitlines():
            if line.startswith("MemAvailable:"):
                return int(line.split()[1]) * 1024
    except (OSError, ValueError, IndexError):
        pass
    return 0


def ram_temproot(ram_dir=RAM_DIR, memory=None):
    """``ram_dir`` when it is writable and there is room for the files of a full run, else None."""
    try:
        free = shutil.disk_usage(ram_dir).free
    except OSError:
        return None
    memory = available_memory() if memory is None else memory
    if not os.access(ram_dir, os.W_OK | os.X_OK) or free < RAM_DIR_FREE or memory < MEMORY_AVAILABLE:
        return None
    return ram_dir


def spread_slow(items, is_slow, workers):
    """``items`` with the slow ones first in the share of each worker. ``--dist worksteal`` first gives each worker one
    contiguous share of the list; a long test met late in a share leaves the other workers idle at the end."""
    slow = [item for item in items if is_slow(item)]
    rest = [item for item in items if not is_slow(item)]
    ordered = []
    left = len(items)
    taken = 0
    for worker in range(workers):
        share = left // (workers - worker)
        left -= share
        head = slow[worker::workers]
        fill = max(0, share - len(head))
        ordered += head + rest[taken:taken + fill]
        taken += fill
    return ordered + rest[taken:]
