"""Backend factory, kept separate from :mod:`backends.base`.

``backends.base`` defines the ``Backend`` protocol and ``BackendBase`` that every
concrete backend inherits from.  The factory has to *reach* those concrete
backends, so living in ``base.py`` it forced an import cycle:

    backends.base -> backends.python.translator -> backends.base

The imports below are already lazy (they run inside the function), so nothing
actually breaks at runtime, but the cycle is real in the module graph and it
makes import order load-bearing.  Keeping the factory in its own module
restores a single direction: concrete backend -> ``backends.base``.
"""

from __future__ import annotations

import os
from typing import TYPE_CHECKING, Literal, overload

if TYPE_CHECKING:  # pragma: no cover - import cycle guard, typing only
    from backends.base import Backend
    from backends.rust.compiler import NativeBackend


def _trusted_from_env() -> bool:
    """Read POLYGLOT_TRUSTED; anything other than "1" is untrusted."""
    return os.environ.get("POLYGLOT_TRUSTED", "0") == "1"


# The protocol below declares ``compile(program)`` and nothing else, but the
# native backend also takes a module name and the two cache keywords every
# caller of a Rust build needs. Without the overload, a ``get_backend("native")``
# caller reads as calling a protocol method with unexpected keywords; the
# registry knows which concrete class answers each name, so it says so.
@overload
def get_backend(
    name: Literal["native"],
    *,
    trusted: bool | None = None,
    target_width: None = None,
) -> NativeBackend: ...
@overload
def get_backend(
    name: str = "python",
    *,
    trusted: bool | None = None,
    target_width: int | None = None,
) -> Backend: ...
def get_backend(
    name: str = "python",
    *,
    trusted: bool | None = None,
    target_width: int | None = None,
) -> Backend:
    """Return a backend by name.

    Args:
        name: "python" (transpile to Python AST), "native" (compile
            to a Rust/PyO3 extension), "wasm" (emit WAT and run it
            through wasmtime), "c99" (emit a C translation unit, compile it
            with the system compiler and bind it through ctypes),
            or "jit" (encode AArch64 machine code directly; macOS on
            Apple Silicon only). Default: "python".
        trusted: Allow compilation of untrusted input. If None, read
            from POLYGLOT_TRUSTED (default: "0"). See SECURITY.md.
        target_width: Simulate a 32- or 64-bit usize/isize target.
            Python backend only; must be None for native and wasm.

    Returns:
        A Backend with a .compile(program) method that returns a
        namespace dict.

    Raises:
        ValueError: Unknown backend name, or target_width passed to
            the native backend.
        UntrustedCompileError: On .compile() if trusted=False.
    """
    if trusted is None:
        trusted = _trusted_from_env()
    if name == "python":
        from backends.python.translator import PythonBackend

        return PythonBackend(trusted=trusted, target_width=target_width)
    if name == "native":
        if target_width is not None:
            raise ValueError("target_width is supported only by the Python backend")
        from backends.rust.compiler import NativeBackend

        return NativeBackend(trusted=trusted)
    if name == "wasm":
        if target_width is not None:
            raise ValueError("target_width is supported only by the Python backend")
        from backends.wasm.codegen import WasmBackend

        return WasmBackend(trusted=trusted)
    if name == "jit":
        if target_width is not None:
            raise ValueError("target_width is supported only by the Python backend")
        from backends.jit.backend import JITBackend

        return JITBackend(trusted=trusted)

    if name == "auto":
        if target_width is not None:
            raise ValueError("target_width is supported only by the Python backend")
        from backends.auto import AutoBackend

        return AutoBackend(trusted=trusted)

    if name == "zig":
        if target_width is not None:
            raise ValueError("target_width is supported only by the Python backend")
        from zig.backend import ZigBackend

        return ZigBackend(trusted=trusted)

    if name == "c99":
        if target_width is not None:
            raise ValueError("target_width is supported only by the Python backend")
        from backends.c99 import C99Backend

        return C99Backend(trusted=trusted)

    if name == "bytecode":
        # Phase 1 of the seventh backend: a small stack VM over the shared IR.
        # It refuses constructs outside its subset at compile time rather than
        # at run time, so it can sit in the registry without a parity claim.
        if target_width is not None:
            raise ValueError("target_width is supported only by the Python backend")
        from backends.bytecode import BytecodeBackend

        return BytecodeBackend(trusted=trusted)
    raise ValueError(f"Unknown backend: {name!r}")


__all__ = ["get_backend"]
