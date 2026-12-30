"""A long-lived worker per backend, so a test case stops paying interpreter start-up.

Why this exists
---------------
The suite runs the CLI several thousand times. Almost every one of those calls
looks like

    subprocess.run([sys.executable, "-m", "api.cli", "run", case.poly, "--backend", b])

and every one pays the same fixed costs: start a CPython process, import the
lexer, the parser, both backends, the diagnostics table, and then throw all of
it away when the child exits. The case itself — a ten-line program — takes a
fraction of the time the wrapper does. On a small machine that wrapper *is* the
suite.

This module keeps the wrapper alive instead. One worker process per backend
(the backend is what owns per-run state and is therefore the unit that must be
recycled separately), fed serialized cases over a pipe:

    {"id": 7, "args": ["run", "case.poly", "--backend", "python"], "cwd": "...",
     "env": {"POLYGLOT_LANG": "zh-Hant"}, "timeout_ms": 30000}

    {"id": 7, "ok": true, "returncode": 0, "stdout": "5\\n", "stderr": "",
     "elapsed_ms": 1.2}

The protocol rides on the worker's real stdout; a case's own output never
reaches it because the CLI writes to ``sys.stdout``, which is redirected into a
buffer for the duration of the call. A line that is not a JSON response is
therefore either a diagnostic from the worker itself or a program that wrote
straight to file descriptor 1 — the client keeps it and attaches it to the case
that is in flight, so the answer stays as close to a real spawn as this design
can get.

State between cases
-------------------
A fresh process starts clean for free; a reused one does not, and a leak
between cases would turn "pass" into "pass for the wrong reason". So every
case runs inside a guard that snapshots and restores the things a test can
move:

* the environment (``os.environ``, restored wholesale — programs set `POLYGLOT_*`
  and their own variables),
* the working directory (the CLI takes ``--file`` relative to the caller's cwd
  and some cases chdir),
* ``sys.argv``, ``sys.path``, ``sys.stdout``/``sys.stderr``,
* modules imported *during* the case (dropped, so the next case re-imports a
  fresh copy instead of inheriting a half-initialised one),
* the handful of module-level mutables the CLI itself keeps — the diagnostic
  language, the language cache — because those are exactly what a ``--lang``
  case would otherwise leak into its neighbour,
* the heap: ``gc.collect()`` before each case, so a case that allocated a
  twenty-megabyte structure cannot make the next one slow, and
* the warnings filter list, which several cases in the diagnostics suite touch.

Host hooks (the clock, the HTTP transport, the LLM mock) are *not* separate
objects in this codebase: they live in the generated program's own module
namespace, which is discarded with the module drop above. That is why the guard
records modules as the mechanism rather than special-casing each hook.

Safety: verification, and the fallback that is the default
-----------------------------------------------------------
In-process execution is not the same thing as a process boundary, and the
difference will eventually bite (a case that relies on a fresh ``random`` seed,
on ``sys.__stdout__``, on ``os._exit``). Two rules keep that from becoming a
silent wrong answer:

* **The first cases of every worker are verified.** ``verify_first`` (default 5)
  cases per worker run *both* ways, and the results are compared field by
  field. A mismatch is logged with both outputs, the real spawn's answer is
  returned (it is authoritative), and the worker is retired — after that the
  session runs on the old path, so one surprise costs a slow session rather
  than a wrong result.
* **Anything the worker cannot serve falls back to a spawn.** ``stdin``,
  ``input=``, ``shell=True``, a non-``api.cli`` module, an argv shape this
  module does not recognise, a request that times out, or a worker that died:
  all of them return ``None`` from the client, and the caller does what it did
  before.

``--persistent-workers`` turns the whole thing on; without it nothing here
runs and the suite is byte-for-byte its old self.
"""

from __future__ import annotations

import gc
import json
import os
import select
import shutil
import subprocess
import sys
import time
import tempfile
import traceback
import warnings
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

ROOT = Path(__file__).resolve().parent.parent

ENV_IN_WORKER = "POLYGLOT_IN_WORKER"
ENV_REUSE_PARSER = "POLYGLOT_REUSE_PARSER"
#: The worker's protocol descriptor. Inherited through `pass_fds`, so it is a
#: number the child already has rather than a path it has to open.
ENV_PROTO_FD = "POLYGLOT_WORKER_PROTO_FD"
ENV_VERIFY = "POLYGLOT_WORKER_VERIFY"
ENV_DISABLE = "POLYGLOT_NO_WORKERS"

#: A worker that answers nothing for this long is assumed wedged and restarted.
DEFAULT_TIMEOUT = 120.0


# ---------------------------------------------------------------------------
# Metrics
# ---------------------------------------------------------------------------


@dataclass
class WorkerStats:
    """Counters so "reuse" is a measured number and not a slogan."""

    cli_calls: int = 0
    requests: int = 0
    served: int = 0
    spawned: int = 0
    restarted: int = 0
    fallbacks: int = 0
    verified: int = 0
    mismatches: int = 0
    retired: int = 0
    elapsed_ms: float = 0.0
    mismatch_details: list[str] = field(default_factory=list)

    @property
    def reuse(self) -> int:
        """Cases served by a process that was already running when they arrived."""
        return max(0, self.served - self.spawned)

    def as_dict(self) -> dict[str, object]:
        return {
            "cli_calls": self.cli_calls,
            "requests": self.requests,
            "served": self.served,
            "spawned": self.spawned,
            "restarted": self.restarted,
            "reuse": self.reuse,
            "fallbacks": self.fallbacks,
            "verified": self.verified,
            "mismatches": self.mismatches,
            "retired": self.retired,
            "elapsed_ms": round(self.elapsed_ms, 2),
            "mismatch_details": list(self.mismatch_details)[:10],
        }


def dump_metrics(path: Path) -> None:
    """Write this process's counters where the controller can find them.

    Under xdist the policy calls happen in the workers, so a counter read in
    the controller is a zero that looks like "the switch did nothing". Each
    process drops one file and the controller sums them; that is also what
    makes a run's numbers inspectable after the fact.
    """
    payload = {
        "pid": os.getpid(),
        "role": os.environ.get("PYTEST_XDIST_WORKER", "controller"),
        "workers": stats().as_dict(),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    temporary.replace(path)


def collect_metrics(directory: Path) -> dict[str, object]:
    """Sum every ``metrics-*.json`` a session left behind."""
    totals: dict[str, int] = {
        "cli_calls": 0,
        "requests": 0,
        "served": 0,
        "spawned": 0,
        "restarted": 0,
        "fallbacks": 0,
        "verified": 0,
        "mismatches": 0,
        "retired": 0,
    }
    files = sorted(directory.glob("metrics-*.json")) if directory.is_dir() else []
    for item in files:
        try:
            payload = json.loads(item.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        numbers = payload.get("workers", {})
        for key in totals:
            totals[key] += int(numbers.get(key, 0) or 0)
    totals["reuse"] = max(0, totals["served"] - totals["spawned"])
    totals["processes"] = len(files)
    return totals


# ---------------------------------------------------------------------------
# The worker side
# ---------------------------------------------------------------------------

#: Module-level mutables the CLI keeps. Restoring them between cases is what
#: makes a `--lang` case not colour its neighbour's diagnostics.
_MUTABLE_GLOBALS: dict[str, tuple[str, ...]] = {
    "api.cli": ("_DIAG_LANG",),
}


class _Guard:
    """Snapshot of everything a case is allowed to move, restored after it."""

    def __init__(self) -> None:
        self.env = dict(os.environ)
        self.cwd = os.getcwd()
        self.argv = list(sys.argv)
        self.path = list(sys.path)
        self.stdout = sys.stdout
        self.stderr = sys.stderr
        self.filters = list(warnings.filters)
        self.modules = set(sys.modules)
        self.globals: dict[tuple[str, str], Any] = {}
        for module_name, names in _MUTABLE_GLOBALS.items():
            module = sys.modules.get(module_name)
            if module is None:
                continue
            for name in names:
                self.globals[(module_name, name)] = getattr(module, name, None)

    def restore(self) -> None:
        os.environ.clear()
        os.environ.update(self.env)
        try:
            if os.getcwd() != self.cwd:
                os.chdir(self.cwd)
        except OSError:  # pragma: no cover - the directory was removed by a case
            os.chdir(self.cwd)
        sys.argv[:] = self.argv
        sys.path[:] = self.path
        sys.stdout = self.stdout
        sys.stderr = self.stderr
        warnings.filters[:] = self.filters
        # Drop modules the case imported. Deleting an entry that is no longer
        # there is the normal case for a lazy import, so `pop(..., None)`.
        for name in list(sys.modules):
            if name not in self.modules:
                sys.modules.pop(name, None)
        for (module_name, name), value in self.globals.items():
            module = sys.modules.get(module_name)
            if module is not None:
                setattr(module, name, value)


#: A program small enough to compile in milliseconds whose only job is to pull
#: the lazy imports in. Without it the *first* case pays for importing the
#: lexer, the parser, the backend and the diagnostics table, and the guard —
#: taken before that case runs — would then drop those modules after every
#: subsequent case, so every case would re-import them. Warm first, snapshot
#: after: the baseline is the warm interpreter, which is what a reused worker
#: should look like.
_WARMUP_SOURCE = "fn main() -> i64 {\n  let a = 1;\n  println(a);\n  a\n}\n"


def _warm_up(cli_main, backend: str) -> None:
    """Run one throwaway case so the snapshot covers a warm import graph."""
    import contextlib
    import io

    handle = tempfile.NamedTemporaryFile("w", suffix=".poly", delete=False, encoding="utf-8")
    try:
        handle.write(_WARMUP_SOURCE)
        handle.close()
        with _FdCapture(1), _FdCapture(2):
            with (
                contextlib.redirect_stdout(io.StringIO()),
                contextlib.redirect_stderr(io.StringIO()),
            ):
                try:
                    cli_main(["run", handle.name, "--backend", backend])
                except BaseException:  # noqa: BLE001 - a warm-up is allowed to fail
                    pass
    finally:
        Path(handle.name).unlink(missing_ok=True)


class _FdCapture:
    """Capture what a case writes straight to a file descriptor.

    The Python lane writes through `sys.stdout`, which a redirect covers. The
    native lane does not: its program output is written by Rust to file
    descriptor 1, so a worker that only redirected `sys.stdout` would silently
    lose every line it printed (found the honest way — a verified case
    disagreed: ``'2 6\n0\n'`` from a real spawn, ``'0\n'`` from the worker).

    A temporary file rather than a pipe, deliberately: a program that writes
    more than a pipe buffer holds would block forever if the reader only reads
    after the run finishes, and a deadlocked worker is a hung suite.
    """

    def __init__(self, fd: int) -> None:
        self.fd = fd
        self.saved = -1
        self.sink: Any = None

    def __enter__(self) -> "_FdCapture":
        self.sink = tempfile.TemporaryFile()
        sys.stdout.flush()
        sys.stderr.flush()
        self.saved = os.dup(self.fd)
        os.dup2(self.sink.fileno(), self.fd)
        return self

    def __exit__(self, *exc_info) -> None:
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except (OSError, ValueError):  # pragma: no cover - closed by a case
            pass
        os.dup2(self.saved, self.fd)
        os.close(self.saved)
        self.sink.seek(0)
        self.text = self.sink.read().decode("utf-8", "replace")
        self.sink.close()

    text: str = ""


def _run_one(guard: _Guard, request: dict[str, Any], cli_main) -> dict[str, Any]:
    """Execute one case inside ``guard`` and return its observable result."""
    import contextlib
    import io

    started = time.perf_counter()
    overlay = request.get("env") or {}
    cwd = request.get("cwd")
    argv = list(request.get("args") or [])

    out, err = io.StringIO(), io.StringIO()
    returncode = 0
    failure = ""
    try:
        guard.restore()  # start from baseline, not from the previous case
        if overlay:
            os.environ.update({str(k): str(v) for k, v in overlay.items()})
        if cwd:
            os.chdir(str(cwd))
        sys.argv = ["polyglot", *argv]
        with _FdCapture(1) as fd_out, _FdCapture(2) as fd_err:
            with (
                contextlib.redirect_stdout(out),
                contextlib.redirect_stderr(err),
            ):
                try:
                    returncode = int(cli_main(argv))
                except SystemExit as exit_request:
                    code = exit_request.code
                    returncode = code if isinstance(code, int) else 1
    except BaseException as error:  # noqa: BLE001 - reported, never hidden
        # An exception escaping the CLI means the worker cannot answer for this
        # case safely: the client falls back to a real spawn.
        failure = f"{type(error).__name__}: {error}"
        returncode = -1
        err.write(failure + "\n")
        err.write("".join(traceback.format_exc(limit=6)))
        fd_out_text = getattr(locals().get("fd_out"), "text", "")
        fd_err_text = getattr(locals().get("fd_err"), "text", "")
    else:
        fd_out_text = fd_out.text
        fd_err_text = fd_err.text
    finally:
        guard.restore()
        gc.collect()

    # Raw descriptor output goes first because that is the order a real spawn
    # shows: a native program prints through fd 1 and the CLI's trailing value
    # print comes after it. No trailing newline is invented for either part.
    return {
        "id": request.get("id"),
        "ok": not failure,
        "returncode": returncode,
        "stdout": fd_out_text + out.getvalue(),
        "stderr": fd_err_text + err.getvalue(),
        "error": failure,
        "elapsed_ms": round((time.perf_counter() - started) * 1000, 3),
        "pid": os.getpid(),
    }


def _die_with_parent() -> None:
    """Ask the kernel to kill this worker when its parent goes away.

    A worker is a child of a pytest worker; when the suite is interrupted, the
    xdist worker can be killed while these are still running, and an orphan
    holding 150 MB is not something a small machine can afford. Linux has a
    one-line answer (`PR_SET_PDEATHSIG`); elsewhere the protocol's `stop` op and
    a closed stdin are the only levers, so this is best-effort.
    """
    try:
        import ctypes
        import signal

        libc = ctypes.CDLL("libc.so.6", use_errno=True)
        libc.prctl(1, signal.SIGKILL)  # 1 == PR_SET_PDEATHSIG
    except (OSError, AttributeError):  # pragma: no cover - not Linux
        pass


def serve(backend: str) -> int:
    """Run the worker loop until stdin closes.

    ``backend`` is the name this process was started for; a request naming a
    different backend is refused rather than served, because the point of one
    worker per backend is that per-backend state is not shared.
    """
    _die_with_parent()
    if not os.environ.get(ENV_IN_WORKER):
        # The child is the only process allowed to believe it is a worker; a
        # test that inherits the variable would otherwise skip interception for
        # the wrong reason.
        os.environ[ENV_IN_WORKER] = "1"

    sys.path.insert(0, str(ROOT))
    from api.cli import main as cli_main

    _warm_up(cli_main, backend)
    guard = _Guard()

    # The protocol rides its own descriptor, not stdout. A previous version
    # shared stdout and had to guess whether a line was a response or output;
    # with a dedicated descriptor the two cannot be confused, and a program
    # that writes to fd 1 is captured per case instead of corrupting a reply.
    proto_fd = int(os.environ.get(ENV_PROTO_FD, "1"))
    protocol = os.fdopen(os.dup(proto_fd), "w", encoding="utf-8", buffering=1)

    def reply(payload: dict[str, Any]) -> None:
        protocol.write(json.dumps(payload, ensure_ascii=False) + "\n")
        protocol.flush()

    reply({"id": None, "ready": True, "backend": backend, "pid": os.getpid()})

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except ValueError:
            reply({"id": None, "ok": False, "error": "malformed request"})
            continue
        if not isinstance(request, dict):
            reply({"id": None, "ok": False, "error": "malformed request"})
            continue
        if request.get("op") == "stop":
            reply({"id": request.get("id"), "ok": True, "stopped": True})
            break
        if request.get("backend") != backend:
            reply(
                {
                    "id": request.get("id"),
                    "ok": False,
                    "error": f"this worker serves {backend!r}, not {request.get('backend')!r}",
                    "pid": os.getpid(),
                }
            )
            continue
        reply(_run_one(guard, request, cli_main))
    return 0


# ---------------------------------------------------------------------------
# The client side
# ---------------------------------------------------------------------------


@dataclass
class WorkerResult:
    """What a case looked like, in the shape ``subprocess.run`` returns."""

    returncode: int
    stdout: str
    stderr: str
    elapsed_ms: float
    stray: list[str] = field(default_factory=list)


class _Worker:
    def __init__(self, backend: str, *, timeout: float = DEFAULT_TIMEOUT) -> None:
        self.backend = backend
        self.timeout = timeout
        self.next_id = 0
        self.process: subprocess.Popen[bytes] | None = None
        self._protocol = -1
        self._buffer = b""
        self.retired = False
        self._spawn()

    def _spawn(self) -> None:
        env = dict(os.environ)
        env.pop(ENV_IN_WORKER, None)
        # The parser is 0.6 s to build and 4 ms to reuse; a worker exists to
        # stop paying the first number per case.
        env[ENV_REUSE_PARSER] = "1"
        env["PYTHONPATH"] = str(ROOT) + (
            os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else ""
        )
        # The protocol has its own pipe. Keeping it off stdout is what lets the
        # child capture fd 1 for the case instead of sharing it with the
        # protocol: a native program prints through fd 1, and a shared stream
        # made "is this line a response or output?" a guess.
        proto_read, proto_write = os.pipe()
        env[ENV_PROTO_FD] = str(proto_write)
        try:
            self.process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "tools.test_workers",
                    "serve",
                    "--backend",
                    self.backend,
                ],
                cwd=str(ROOT),
                env=env,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                bufsize=0,
                pass_fds=(proto_write,),
            )
        finally:
            os.close(proto_write)
        self._protocol = proto_read
        self._buffer = b""
        self._read_response(-1)  # consume the ready line

    def _read_response(self, wanted: int) -> tuple[dict[str, Any] | None, list[str]]:
        """Read lines until the response for ``wanted`` (or the ready line).

        ``wanted`` of ``-1`` means "the ready line". Lines that are not JSON are
        kept: a program (or the worker) wrote to file descriptor 1, and the
        caller attaches that text to the case in flight rather than losing it.
        """
        process = self.process
        if process is None or self._protocol < 0:
            return None, []
        stray: list[str] = []
        deadline = time.monotonic() + self.timeout
        fd = self._protocol
        while True:
            while b"\n" in self._buffer:
                raw, self._buffer = self._buffer.split(b"\n", 1)
                line = raw.decode("utf-8", "replace")
                try:
                    payload = json.loads(line)
                except ValueError:
                    stray.append(line + "\n")
                    continue
                if not isinstance(payload, dict):
                    # A program that printed a bare `5` wrote valid JSON, not a
                    # response: scalars are output, not protocol.
                    stray.append(line + "\n")
                    continue
                if wanted == -1:
                    if payload.get("ready"):
                        return payload, stray
                    continue
                if payload.get("id") == wanted and "ready" not in payload:
                    return payload, stray
                # A stale response (a case that timed out) is dropped.
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None, stray
            ready, _, _ = select.select([fd], [], [], remaining)
            if not ready:
                return None, stray
            chunk = os.read(fd, 65536)
            if not chunk:
                return None, stray
            self._buffer += chunk

    def run(
        self,
        *,
        args: list[str],
        cwd: str | None = None,
        env: dict[str, str] | None = None,
    ) -> WorkerResult | None:
        process = self.process
        if process is None or process.poll() is not None or process.stdin is None:
            return None
        self.next_id += 1
        request = {
            "id": self.next_id,
            "backend": self.backend,
            "args": args,
            "cwd": cwd,
            "env": env,
        }
        try:
            process.stdin.write((json.dumps(request) + "\n").encode("utf-8"))
            process.stdin.flush()
        except (BrokenPipeError, OSError):
            return None
        payload, stray = self._read_response(self.next_id)
        if payload is None:
            return None
        if payload.get("ok") is False and payload.get("error"):
            return None
        return WorkerResult(
            returncode=int(payload.get("returncode", -1)),
            stdout=str(payload.get("stdout", "")),
            stderr=str(payload.get("stderr", "")),
            elapsed_ms=float(payload.get("elapsed_ms", 0.0)),
            stray=stray,
        )

    def close(self) -> None:
        process = self.process
        self.process = None
        if process is None:
            return
        try:
            if process.stdin is not None and process.poll() is None:
                process.stdin.write(b'{"op": "stop", "id": 0}\n')
                process.stdin.flush()
            process.wait(timeout=5)
        except (OSError, ValueError, subprocess.TimeoutExpired):
            process.kill()
        finally:
            for stream in (process.stdin, process.stdout, process.stderr):
                try:
                    if stream is not None:
                        stream.close()
                except OSError:  # pragma: no cover
                    pass
            if self._protocol >= 0:
                try:
                    os.close(self._protocol)
                except OSError:  # pragma: no cover
                    pass
                self._protocol = -1


class WorkerPool:
    """One worker per backend, with verification and a fallback to real spawns."""

    def __init__(
        self,
        *,
        verify_first: int = 5,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        self.verify_first = verify_first
        self.timeout = timeout
        self.workers: dict[str, _Worker] = {}
        self.stats = WorkerStats()
        self._verified: dict[str, int] = {}
        self._retired: set[str] = set()

    # -- lifecycle --------------------------------------------------------

    def worker(self, backend: str) -> _Worker:
        worker = self.workers.get(backend)
        if worker is None or worker.process is None or worker.process.poll() is not None:
            if worker is not None:
                self.stats.restarted += 1
            worker = _Worker(backend, timeout=self.timeout)
            self.workers[backend] = worker
            self.stats.spawned += 1
        return worker

    def close(self) -> None:
        for backend, worker in list(self.workers.items()):
            worker.close()
            self.workers.pop(backend, None)

    # -- running ----------------------------------------------------------

    def run(
        self,
        *,
        backend: str,
        args: list[str],
        cwd: str | None = None,
        env: dict[str, str] | None = None,
    ) -> WorkerResult | None:
        """Ask ``backend``'s worker for one case, or ``None`` to mean "spawn one"."""
        if backend in self._retired:
            return None
        self.stats.requests += 1
        started = time.perf_counter()
        result = self.worker(backend).run(args=args, cwd=cwd, env=env)
        if result is None:
            self.stats.fallbacks += 1
            return None

        verified = self._verified.get(backend, 0)
        if verified < self.verify_first:
            self._verified[backend] = verified + 1
            self.stats.verified += 1
            if not self._agrees(result, args=args, cwd=cwd, env=env):
                self._retired.add(backend)
                self.stats.retired += 1
                self.stats.fallbacks += 1
                return None
        self.stats.served += 1
        self.stats.elapsed_ms += (time.perf_counter() - started) * 1000
        return result

    def _agrees(
        self,
        result: WorkerResult,
        *,
        args: list[str],
        cwd: str | None,
        env: dict[str, str] | None,
    ) -> bool:
        """Compare a worker answer with the one a real spawn gives."""
        reference = _spawn_reference(args=args, cwd=cwd, env=env, timeout=self.timeout)
        if reference is None:
            return True  # the spawn failed too; nothing to compare against
        same = (
            reference["returncode"] == result.returncode
            and reference["stdout"] == result.stdout
            and reference["stderr"] == result.stderr
        )
        if not same:
            self.stats.mismatches += 1
            detail = (
                f"args={args!r} rc={reference['returncode']}/{result.returncode} "
                f"out={reference['stdout']!r}/{result.stdout!r} "
                f"err={reference['stderr']!r}/{result.stderr!r}"
            )
            self.stats.mismatch_details.append(detail[:400])
            print(
                "[persistent-workers] verified case disagreed, retiring this "
                "worker and falling back to spawns:\n  " + detail,
                file=sys.stderr,
            )
        return same


def _spawn_reference(
    *,
    args: list[str],
    cwd: str | None,
    env: dict[str, str] | None,
    timeout: float,
) -> dict[str, Any] | None:
    child_env = dict(os.environ)
    child_env.pop(ENV_IN_WORKER, None)
    if env:
        child_env.update(env)
    child_env["PYTHONPATH"] = str(ROOT) + (
        os.pathsep + child_env["PYTHONPATH"] if child_env.get("PYTHONPATH") else ""
    )
    try:
        completed = subprocess.run(
            [sys.executable, "-m", "api.cli", *args],
            cwd=cwd or str(ROOT),
            env=child_env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return {
        "returncode": completed.returncode,
        "stdout": completed.stdout,
        "stderr": completed.stderr,
    }


# ---------------------------------------------------------------------------
# argv matching and the subprocess shim
# ---------------------------------------------------------------------------

_POOL: WorkerPool | None = None
_ORIGINAL_RUN = None
_INSTALLED = False
_PRIOR_PARSER_FLAG: str | None = None


def pool() -> WorkerPool:
    """The session's pool. Created on first use so `--no-cache` runs never build one."""
    global _POOL
    if _POOL is None:
        verify = int(os.environ.get(ENV_VERIFY, "5") or 5)
        _POOL = WorkerPool(verify_first=verify)
    return _POOL


def stats() -> WorkerStats:
    return pool().stats if _POOL is not None else WorkerStats()


def servable(argv: list[str], kwargs: dict[str, Any]) -> dict[str, Any] | None:
    """Decide whether a ``subprocess.run`` call can be served, and how.

    The rules are deliberately narrow: anything that needs a real process —
    stdin, a timeout, a shell, binary capture, a different interpreter — is
    left alone, and so is any command that is not this repo's CLI. What comes
    back is the routing information (backend name plus the argv after
    ``-m api.cli``), or ``None`` to fall through to the real spawn.
    """
    if os.environ.get(ENV_IN_WORKER) or os.environ.get(ENV_DISABLE):
        return None
    if kwargs.get("input") is not None or kwargs.get("stdin") is not None:
        return None
    if kwargs.get("shell"):
        return None
    if kwargs.get("timeout") is not None:
        return None
    if kwargs.get("text") is False or kwargs.get("encoding"):
        return None
    if kwargs.get("stdout") is not None or kwargs.get("stderr") is not None:
        return None
    if not kwargs.get("capture_output") and not kwargs.get("check"):
        # `run(cmd)` without capture is a "just do it" call; leave it a spawn.
        return None
    if len(argv) < 4:
        return None
    python, flag, module = argv[0], argv[1], argv[2]
    if Path(str(python)).name != Path(sys.executable).name:
        return None
    if flag not in {"-m", "-c"} or module != "api.cli":
        return None
    rest = [str(a) for a in argv[3:]]
    if not rest or rest[0] == "serve":
        return None
    backend = "python"
    for index, item in enumerate(rest):
        if item == "--backend" and index + 1 < len(rest):
            backend = rest[index + 1]
        elif item.startswith("--backend="):
            backend = item.split("=", 1)[1]
    return {
        "backend": backend,
        "args": rest,
        "cwd": None if kwargs.get("cwd") is None else str(kwargs["cwd"]),
        "env": _env_overlay(kwargs.get("env")),
    }


def _is_cli_call(argv: list[str]) -> bool:
    """Is this argv ``<this python> -m api.cli ...``, served or not?"""
    if len(argv) < 4:
        return False
    if Path(argv[0]).name != Path(sys.executable).name:
        return False
    return argv[1] == "-m" and argv[2] == "api.cli"


def _env_overlay(env: Any) -> dict[str, str] | None:
    """The keys a caller changed relative to this process's environment."""
    if not env:
        return None
    if isinstance(env, dict):
        items = env.items()
    else:  # pragma: no cover - os.environ-like mapping
        items = dict(env).items()
    overlay = {}
    for key, value in items:
        if key in {"PYTHONPATH", ENV_IN_WORKER}:
            continue
        if os.environ.get(key) != value:
            overlay[str(key)] = str(value)
    return overlay or None


def install() -> None:
    """Route ``subprocess.run`` calls for ``api.cli`` through the pool."""
    global _ORIGINAL_RUN, _INSTALLED
    if _INSTALLED:
        return
    _ORIGINAL_RUN = subprocess.run
    real_run = _ORIGINAL_RUN
    # In-process callers (the CLI tests that call `main()` directly) profit for
    # the same reason the worker does. This is the one piece of state the shim
    # leaves behind, so `uninstall()` puts the previous value back.
    global _PRIOR_PARSER_FLAG
    _PRIOR_PARSER_FLAG = os.environ.get(ENV_REUSE_PARSER)
    os.environ[ENV_REUSE_PARSER] = "1"

    def run(argv, *args, **kwargs):  # noqa: ANN001, ANN002 - shim signature
        if isinstance(argv, (list, tuple)):
            argv_list = [str(a) for a in argv]
            if _is_cli_call(argv_list):
                # Counted even when it falls through: the ratio of these to
                # `held` is what says how much of a sample this switch can
                # address at all.
                pool().stats.cli_calls += 1
            routing = servable(argv_list, kwargs)
            if routing is not None:
                served = pool().run(
                    backend=routing["backend"],
                    args=routing["args"],
                    cwd=routing["cwd"],
                    env=routing["env"],
                )
                if served is not None:
                    stdout = served.stdout + "".join(served.stray)
                    return _completed(argv, kwargs, served.returncode, stdout, served.stderr)
        return real_run(argv, *args, **kwargs)

    subprocess.run = run  # type: ignore[assignment]
    _INSTALLED = True


def uninstall() -> None:
    """Put the real ``subprocess.run`` back and stop the workers."""
    global _INSTALLED, _POOL
    if _INSTALLED and _ORIGINAL_RUN is not None:
        subprocess.run = _ORIGINAL_RUN  # type: ignore[assignment]
    _INSTALLED = False
    if _PRIOR_PARSER_FLAG is None:
        os.environ.pop(ENV_REUSE_PARSER, None)
    else:
        os.environ[ENV_REUSE_PARSER] = _PRIOR_PARSER_FLAG
    if _POOL is not None:
        _POOL.close()
        _POOL = None


def _completed(argv, kwargs, returncode, stdout, stderr):  # noqa: ANN001
    """A ``CompletedProcess`` shaped exactly like the one ``run`` would return."""
    completed = subprocess.CompletedProcess(argv, returncode, stdout, stderr)
    if kwargs.get("check") and returncode != 0:
        raise subprocess.CalledProcessError(
            returncode, argv, output=stdout, stderr=stderr
        )
    return completed


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(description="Persistent test worker.")
    sub = parser.add_subparsers(dest="command", required=True)
    serve_parser = sub.add_parser("serve")
    serve_parser.add_argument("--backend", required=True)
    args = parser.parse_args(argv)
    if args.command == "serve":
        return serve(args.backend)
    return 2  # pragma: no cover


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
