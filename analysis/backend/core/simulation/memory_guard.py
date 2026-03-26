"""Memory monitoring for simulation workers.

Checks process memory usage and raises MemoryLimitExceeded
when the configured limit is exceeded.
"""

from __future__ import annotations

import os


class MemoryLimitExceeded(Exception):
    """Raised when a worker exceeds its memory budget."""


def get_memory_mb() -> float:
    """Return current process RSS in MB (cross-platform)."""
    try:
        import psutil
        return psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024)
    except ImportError:
        # Fallback: Windows-only via ctypes
        try:
            import ctypes
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]

            class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
                _fields_ = [
                    ("cb", ctypes.c_ulong),
                    ("PageFaultCount", ctypes.c_ulong),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            pmc = PROCESS_MEMORY_COUNTERS()
            pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
            psapi = ctypes.windll.psapi  # type: ignore[attr-defined]
            handle = kernel32.GetCurrentProcess()
            if psapi.GetProcessMemoryInfo(handle, ctypes.byref(pmc), pmc.cb):
                return pmc.WorkingSetSize / (1024 * 1024)
        except Exception:
            pass
        return 0.0


def check_memory(limit_mb: int) -> None:
    """Raise MemoryLimitExceeded if current process exceeds *limit_mb*."""
    if limit_mb <= 0:
        return
    mem = get_memory_mb()
    if mem > limit_mb:
        raise MemoryLimitExceeded(
            f"Memory usage {mem:.0f} MB exceeds limit {limit_mb} MB"
        )
