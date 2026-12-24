"""Deterministic allocator OOM and I/O fault injection harness."""

from __future__ import annotations

from .allocator import (
    FaultAllocator,
    FaultSchedule,
    InjectedOOM,
    make_stress_schedules,
)
from .io_seam import (
    IO_ERROR_CODES,
    IO_KIND_TO_CODE,
    HostSeam,
    IoError,
    TcpError,
    install_into_namespace,
)

__all__ = [
    "IO_ERROR_CODES",
    "IO_KIND_TO_CODE",
    "FaultAllocator",
    "FaultSchedule",
    "HostSeam",
    "InjectedOOM",
    "IoError",
    "TcpError",
    "install_into_namespace",
    "make_stress_schedules",
]
