"""The host seam: the outside-world calls the VM is allowed to make.

The language reaches the host through reserved names (``__time_now_ms`` and
friends), not through declared functions.  ``backends/errors.HOST_CALL_ARITIES``
is the table both lanes read for the parameter count, so a malformed call is the
same ``E003`` everywhere.

Phase 4 supports the ``std:time`` seam only — the five hooks ``stdlib/time.poly``
calls.  The rest of the table (the ten ``__fs_*`` hooks, ``__http_send``,
``__tcp_exchange``, ``__tls_exchange``) is refused by name at lower time: those
hooks touch the network and the filesystem, which is a decision for its own
phase, not something to smuggle in with the clock.

Two tables ship here:

* :func:`real_host` — the same implementation the python lane uses
  (``time.time_ns()``, ``time.monotonic_ns()``, ``time.sleep``);
* :class:`MockClock` — a deterministic clock the tests inject, so a program can
  be checked without depending on the wall clock.  It only advances when the
  program asks it to sleep, exactly like the seam's ``millis > 0`` guard.
"""

from __future__ import annotations

from typing import Any, Callable

__all__ = [
    "SUPPORTED_HOSTS",
    "MockClock",
    "default_host",
    "real_host",
]

#: The host names this phase implements, in the order the seam table lists them.
SUPPORTED_HOSTS = (
    "__time_now_ms",
    "__time_now_ns",
    "__time_monotonic_ms",
    "__time_monotonic_ns",
    "__time_sleep_ms",
)

#: Host name -> (callable, ...) is a plain dict at run time; the VM looks names
#: up in it and never asks the program which ones exist.
HostTable = dict[str, Callable[..., Any]]


def real_host() -> HostTable:
    """The wall clock the python lane also reports."""
    import time

    return {
        "__time_now_ms": lambda: time.time_ns() // 1_000_000,
        "__time_now_ns": lambda: time.time_ns(),
        "__time_monotonic_ms": lambda: time.monotonic_ns() // 1_000_000,
        "__time_monotonic_ns": lambda: time.monotonic_ns(),
        "__time_sleep_ms": _real_sleep,
    }


def _real_sleep(millis: int) -> None:
    import time

    if millis > 0:
        time.sleep(millis / 1000.0)


def default_host() -> HostTable:
    """What a VM uses when the caller does not inject a table."""
    return real_host()


class MockClock:
    """A clock that only moves when the program sleeps.

    ``wall_ms`` is an epoch-like value, ``monotonic_ms`` counts from zero, and
    both advance together, so ``__time_now_ns() == __time_now_ms() * 1_000_000``
    holds and a test can state exact expectations::

        clock = MockClock()
        ns = compile_source(src, host=clock.table)
        clock.monotonic_ms        # how far the program slept, in total
    """

    def __init__(self, *, wall_ms: int = 1_700_000_000_000, monotonic_ms: int = 0) -> None:
        self.wall_ms = int(wall_ms)
        self.monotonic_ms = int(monotonic_ms)
        #: Total milliseconds the program asked to sleep (never negative).
        self.slept_ms = 0

    # -- the five hooks ----------------------------------------------------

    def now_ms(self) -> int:
        return self.wall_ms

    def now_ns(self) -> int:
        return self.wall_ms * 1_000_000

    def monotonic_now_ms(self) -> int:
        return self.monotonic_ms

    def monotonic_now_ns(self) -> int:
        return self.monotonic_ms * 1_000_000

    def sleep_ms(self, millis: int) -> None:
        # The seam ignores a non-positive request; the reference lane is the
        # same shape, and a negative sleep must not rewind the clock.
        if millis > 0:
            self.wall_ms += millis
            self.monotonic_ms += millis
            self.slept_ms += millis
        return None

    @property
    def table(self) -> HostTable:
        """The dict a :class:`~bytecode.vm.VM` takes as ``host=``."""
        return {
            "__time_now_ms": self.now_ms,
            "__time_now_ns": self.now_ns,
            "__time_monotonic_ms": self.monotonic_now_ms,
            "__time_monotonic_ns": self.monotonic_now_ns,
            "__time_sleep_ms": self.sleep_ms,
        }
