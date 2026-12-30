"""Build and load the C translation unit produced by the ``c99`` backend.

The pipeline is short and deliberately visible:

    Program -> C source -> cc -std=c99 -O2 -fPIC -shared -> .so -> ctypes

There is no hidden state between the steps. The generated source is written next to
the artifact so a refusal or a wrong answer can be inspected as C rather than
guessed at from a traceback, and the cache key covers both the source and the
compiler identity — the same lesson the native backend learned when a PyO3
extension built for one interpreter was handed to another.

Export convention: every Polyglot function is emitted as ``pg_<name>`` with C
scalar signatures only, so a Python caller can bind it with ``ctypes`` without a
marshalling layer beyond the three scalar types the emitter supports.
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

from backends.base import BackendBase
from backends.c99.codegen import (
    STRING_C_TYPE,
    C99UnsupportedError,
    CCodeGen,
    emit,
)
from compiler.analysis.monomorph import monomorphize
from compiler.core.ast_nodes import Program

__all__ = [
    "C99Backend",
    "C99ToolchainError",
    "C99UnsupportedError",
    "build_c_source",
    "compile_c99",
    "emit",
    "find_cc",
]

_CTYPES = {
    "long long": ctypes.c_longlong,
    "double": ctypes.c_double,
    "int": ctypes.c_int,
    "const char *": ctypes.c_char_p,
    "void": None,
    "pg_gen *": ctypes.c_void_p,
}


class C99ToolchainError(RuntimeError):
    """No C compiler was found, or the compiler rejected the generated source."""

    def __init__(
        self, message: str, *, stderr: str = "", command: tuple[str, ...] = ()
    ) -> None:
        super().__init__(message)
        self.stderr = stderr
        self.command = command


def find_cc() -> str:
    """Return the C compiler to use, honouring ``POLYGLOT_CC``."""
    override = os.environ.get("POLYGLOT_CC")
    if override:
        if shutil.which(override) is None:
            raise C99ToolchainError(
                f"POLYGLOT_CC={override!r} is not an executable on PATH"
            )
        return shutil.which(override) or override
    for candidate in ("cc", "gcc", "clang"):
        found = shutil.which(candidate)
        if found:
            return found
    raise C99ToolchainError(
        "the c99 backend needs a C compiler: none of cc, gcc or clang is on PATH "
        "(set POLYGLOT_CC to an absolute path to override)"
    )


def _test_cache_root() -> Path | None:
    """The shared cache, when the test runner asked for it.

    ``POLYGLOT_TEST_CACHE_DIR`` is set by the suite; ``POLYGLOT_NO_CACHE`` (the
    ``--no-cache`` flag) takes it away again so a build somebody suspects can
    be reproduced for real.
    """
    root = os.environ.get("POLYGLOT_TEST_CACHE_DIR")
    if not root:
        return None
    if os.environ.get("POLYGLOT_NO_CACHE", "") in {"1", "true", "yes"}:
        return None
    return Path(root)


def _compile_into(
    target_dir: Path,
    *,
    source: str,
    compiler: str,
    flags: tuple[str, ...],
    module_name: str,
    keep_source: bool,
) -> Path:
    """Write the C file and build ``lib<module>.so`` inside ``target_dir``."""
    target_dir.mkdir(parents=True, exist_ok=True)
    artifact = target_dir / f"lib{module_name}.so"
    c_path = target_dir / f"{module_name}.c"
    if keep_source or not c_path.is_file():
        c_path.write_text(source, encoding="utf-8")
    temporary = target_dir / f".{artifact.name}.{os.getpid()}.tmp"
    command = (compiler, *flags, "-o", str(temporary), str(c_path))
    try:
        completed = subprocess.run(
            command, capture_output=True, text=True, timeout=120, check=False
        )
    except OSError as error:  # pragma: no cover - depends on the host
        raise C99ToolchainError(
            f"could not run the C compiler {compiler!r}: {error}"
        ) from error
    if completed.returncode != 0:
        raise C99ToolchainError(
            f"the C compiler rejected the generated source (exit {completed.returncode})",
            stderr=completed.stderr,
            command=command,
        )
    os.replace(temporary, artifact)
    return artifact


def build_c_source(
    source: str,
    *,
    module_name: str = "polyglot_c99",
    cache_dir: str | Path | None = None,
    cc: str | None = None,
    keep_source: bool = True,
) -> Path:
    """Compile ``source`` into a shared library and return its path.

    The cache key covers the source text, the compiler path and the flags, so a
    different compiler never reuses another compiler's artifact.

    Under the test runner (``POLYGLOT_TEST_CACHE_DIR``) the artifact goes
    through :mod:`tools.test_artifacts` instead, which adds two things this
    function cannot: the compiler *version* in the key (a rebuilt `cc` at the
    same path is a different producer) and a hit/miss counter the run reports.
    A library user keeps the long-standing ``~/.cache/polyglot-c99`` directory.
    """
    compiler = cc or find_cc()
    # On Darwin the linker stamps the output path into the library as its
    # `install_name`, and that is what dyld looks for at load time. The file is
    # built under a temporary name and renamed into the cache, so an
    # install_name of the temporary path names a file that never exists: a
    # second translation unit links fine and then aborts on launch. Naming the
    # library after itself and leaving the directory to `-rpath` is the form
    # that survives the rename, and matches how ELF records only the soname.
    shared = ["-shared"]
    if sys.platform == "darwin":
        shared.append(f"-Wl,-install_name,@rpath/lib{module_name}.so")
    flags = ("-std=c99", "-O2", "-fPIC", *shared, "-lm")

    test_root = _test_cache_root()
    if test_root is not None and cache_dir is None:
        from tools.test_artifacts import build_or_reuse

        entry = build_or_reuse(
            source=source,
            backend="c99",
            kind="so",
            flags=flags,
            cc=compiler,
            extra=f"{module_name}\n{int(bool(keep_source))}",
            meta={
                "module": module_name,
                "compiler": compiler,
                "flags": list(flags),
                "source_chars": len(source),
            },
            producer=lambda directory: _compile_into(
                directory,
                source=source,
                compiler=compiler,
                flags=flags,
                module_name=module_name,
                keep_source=keep_source,
            ),
        )
        return entry.path

    key = hashlib.sha256(
        ("\n".join(flags) + "\n" + compiler + "\n" + source).encode()
    ).hexdigest()[:16]
    root = Path(cache_dir or Path.home() / ".cache" / "polyglot-c99") / key
    artifact = root / f"lib{module_name}.so"
    if artifact.is_file():
        return artifact
    return _compile_into(
        root,
        source=source,
        compiler=compiler,
        flags=flags,
        module_name=module_name,
        keep_source=keep_source,
    )


def _wrap(artifact: Path, c_name: str, param_types: list[str], ret_type: str):
    """Bind one exported C function to a Python callable."""
    library = ctypes.CDLL(str(artifact))
    function = getattr(library, c_name)
    argument_types = [_CTYPES[type_] for type_ in param_types]
    function.argtypes = argument_types
    function.restype = _CTYPES[ret_type]
    is_bool = ret_type == "int"
    is_unit = ret_type == "void"
    is_string = ret_type == STRING_C_TYPE
    str_args = [type_ == STRING_C_TYPE for type_ in param_types]

    def call(*args):
        converted = tuple(
            arg.encode("utf-8") if flag and isinstance(arg, str) else arg
            for arg, flag in zip(args, str_args)
        )
        result = function(*converted)
        if is_unit:
            return None
        if is_bool:
            return bool(result)
        if is_string:
            return result.decode("utf-8") if result is not None else ""
        return result

    call.__name__ = c_name.removeprefix("pg_")
    call.c99_symbol = c_name  # type: ignore[attr-defined]
    call.c99_artifact = artifact  # type: ignore[attr-defined]
    return call


class C99Backend(BackendBase):
    """Compile a Program to a C shared library and expose its functions."""

    name = "c99"

    def __init__(
        self,
        *,
        trusted: bool = True,
        cache_dir: str | Path | None = None,
        cc: str | None = None,
    ) -> None:
        super().__init__(trusted=trusted)
        self.cache_dir = cache_dir
        self.cc = cc
        #: Filled in by :meth:`compile`, so callers can inspect what was built.
        self.last_build: dict[str, object] = {}

    def compile(self, program: Program) -> dict:
        self._check_trust()
        # Ownership is a language rule, not a backend rule: run the shared
        # move/borrow check here so the c99 backend reports the same E009 as
        # the Python and Rust backends before any C is generated.
        from backends.move_check import check_moves

        check_moves(program)
        codegen = CCodeGen(program=monomorphize(program))
        source = codegen.emit()
        signatures = codegen.signatures()
        artifact = build_c_source(source, cache_dir=self.cache_dir, cc=self.cc)
        namespace: dict[str, object] = {}
        for name, c_name, param_types, ret_type in signatures:
            namespace[name] = _wrap(artifact, c_name, param_types, ret_type)
        self.last_build = {
            "artifact": str(artifact),
            "source_chars": len(source),
            "functions": sorted(namespace),
        }
        return namespace


def compile_c99(program: Program, *, trusted: bool = True, **kwargs) -> dict:
    """Convenience wrapper around :class:`C99Backend`."""
    return C99Backend(trusted=trusted, **kwargs).compile(program)
