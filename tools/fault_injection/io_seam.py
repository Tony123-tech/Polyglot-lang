"""Fault-injectable host seam for ``std:io`` and the TCP transport.

The seam can raise any of the E001-E008 ``IoError`` kinds.  A write can be
truncated to ``after_bytes`` before the error is reported (a partial write),
and a read or write fault can skip a number of calls first so a buffered
reader or writer can fail mid-stream.  The buffered types themselves live in
``stdlib/io.poly``; this module only supplies the host bytes and installs the
seam into a compiled namespace.  ``tcp_exchange`` is the fake
``__tcp_exchange`` seam for ``std:http_socket``: it returns ``tcp_reply`` and
maps a queued ``tcp`` fault to a transport error or the exact ``timeout``
string, without opening a socket.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from tools.abi_parity.spec import IO_ERROR_CODES, IO_KIND_TO_CODE

__all__ = [
    "IO_ERROR_CODES",
    "IO_KIND_TO_CODE",
    "HostSeam",
    "IoError",
    "TcpError",
    "install_into_namespace",
]


class TcpError(Exception):
    """A failure reported by the fake TCP seam."""


class IoError(Exception):
    """A structured I/O error carrying one public E001-E008 code."""

    def __init__(self, code: str, kind: str, message: str) -> None:
        if code not in IO_ERROR_CODES:
            raise ValueError(f"unknown IoError code {code!r}")
        super().__init__(f"{code}: {kind}: {message}")
        self.code = code
        self.kind = kind
        self.message = message

    @classmethod
    def from_kind(cls, kind: str, message: str) -> IoError:
        try:
            code = IO_KIND_TO_CODE[kind]
        except KeyError as error:
            raise ValueError(
                f"unknown IoError kind {kind!r}; known: "
                + ", ".join(sorted(IO_KIND_TO_CODE))
            ) from error
        return cls(code, kind, message)


@dataclass
class _ScheduledFault:
    operation: str
    kind: str
    after_bytes: int | None = None
    skip: int = 0
    accepted: int = 0


@dataclass
class HostSeam:
    """In-memory filesystem seam with deterministic fault queues."""

    files: dict[str, str] = field(default_factory=dict)
    faults: list[_ScheduledFault] = field(default_factory=list)
    calls: list[tuple[str, str]] = field(default_factory=list)
    write_sizes: list[int] = field(default_factory=list)
    raw_files: dict[str, bytes] = field(default_factory=dict)
    tcp_reply: str = ""
    tcp_calls: list[tuple[str, int, str, int]] = field(default_factory=list)

    def queue_fault(
        self,
        operation: str,
        kind: str,
        *,
        after_bytes: int | None = None,
        skip: int = 0,
    ) -> None:
        if operation not in {"read", "write", "tcp"}:
            raise ValueError(f"unsupported seam operation {operation!r}")
        # Validate the kind eagerly so a typo cannot hide until a call site.
        if operation == "tcp" and kind == "Timeout":
            pass
        else:
            IoError.from_kind(kind, "validation")
        if after_bytes is not None and after_bytes < 0:
            raise ValueError("after_bytes must be >= 0")
        if isinstance(skip, bool) or not isinstance(skip, int) or skip < 0:
            raise ValueError("skip must be a non-negative int")
        self.faults.append(_ScheduledFault(operation, kind, after_bytes, skip=skip))

    def _peek_fault(self, operation: str) -> _ScheduledFault | None:
        for fault in self.faults:
            if fault.operation != operation:
                continue
            if fault.skip > 0:
                fault.skip -= 1
                return None
            return fault
        return None

    def _consume(self, fault: _ScheduledFault) -> None:
        for index, queued in enumerate(self.faults):
            if queued is fault:
                self.faults.pop(index)
                return

    def _raw_bytes(self, path: str) -> bytes | None:
        if path in self.raw_files:
            return self.raw_files[path]
        if path in self.files:
            return self.files[path].encode("utf-8")
        return None

    def _store_raw(self, path: str, raw: bytes) -> None:
        self.raw_files[path] = raw
        try:
            self.files[path] = raw.decode("utf-8")
        except UnicodeDecodeError:
            self.files[path] = raw.decode("latin-1")

    def _store_text(self, path: str, contents: str) -> None:
        self.files[path] = contents
        self.raw_files[path] = contents.encode("utf-8")

    def _store_at(self, path: str, offset: int, payload: bytes) -> None:
        if offset == 0:
            self._store_raw(path, payload)
            return
        current = bytearray(self._raw_bytes(path) or b"")
        if len(current) < offset:
            current.extend(b"\x00" * (offset - len(current)))
        current[offset : offset + len(payload)] = payload
        self._store_raw(path, bytes(current))

    def read_text(self, path: str) -> str:
        self.calls.append(("read", path))
        fault = self._peek_fault("read")
        if fault is not None:
            self._consume(fault)
            raise IoError.from_kind(fault.kind, f"read {path!r}")
        if path not in self.files:
            raise IoError.from_kind("NotFound", f"read {path!r}: no such file")
        return self.files[path]

    def write_text(self, path: str, contents: str) -> None:
        self.calls.append(("write", path))
        fault = self._peek_fault("write")
        if fault is not None:
            self._consume(fault)
            if fault.after_bytes is not None:
                prefix = contents[: fault.after_bytes]
                self._store_text(path, prefix)
                self.write_sizes.append(len(prefix))
                raise IoError.from_kind(
                    fault.kind,
                    f"write {path!r}: partial {len(prefix)}/{len(contents)}",
                )
            raise IoError.from_kind(fault.kind, f"write {path!r}")
        self._store_text(path, contents)
        self.write_sizes.append(len(contents))

    def read_bytes(self, path: str, offset: int, size: int) -> bytes:
        self.calls.append(("read", path))
        if offset < 0 or size < 0:
            raise IoError.from_kind("InvalidInput", f"read {path!r}: bad range")
        fault = self._peek_fault("read")
        if fault is not None:
            self._consume(fault)
            raise IoError.from_kind(fault.kind, f"read {path!r}")
        raw = self._raw_bytes(path)
        if raw is None:
            raise IoError.from_kind("NotFound", f"read {path!r}: no such file")
        return raw[offset : offset + size]

    def write_bytes(
        self, path: str, offset: int, data: bytes | bytearray | Iterable[int]
    ) -> None:
        self.calls.append(("write", path))
        if offset < 0:
            raise IoError.from_kind("InvalidInput", f"write {path!r}: negative offset")
        if isinstance(data, (bytes, bytearray)):
            payload = bytes(data)
        else:
            payload = bytes(int(byte) & 0xFF for byte in data)

        fault = self._peek_fault("write")
        if fault is not None:
            if fault.after_bytes is not None:
                remaining = fault.after_bytes - fault.accepted
                if len(payload) > remaining:
                    prefix = payload[: max(0, remaining)]
                    self._store_at(path, offset, prefix)
                    self.write_sizes.append(len(prefix))
                    fault.accepted += len(prefix)
                    self._consume(fault)
                    raise IoError.from_kind(
                        fault.kind,
                        f"write {path!r}: partial "
                        f"{fault.accepted}/{fault.accepted + len(payload) - len(prefix)}",
                    )
                self._store_at(path, offset, payload)
                self.write_sizes.append(len(payload))
                fault.accepted += len(payload)
                return
            self._consume(fault)
            raise IoError.from_kind(fault.kind, f"write {path!r}")

        self._store_at(path, offset, payload)
        self.write_sizes.append(len(payload))

    def tcp_exchange(self, host: str, port: int, request: str, timeout_ms: int) -> str:
        """Return ``tcp_reply``; a queued ``tcp`` fault reports the failure."""
        self.calls.append(("tcp", host))
        self.tcp_calls.append((host, int(port), request, int(timeout_ms)))
        fault = self._peek_fault("tcp")
        if fault is not None:
            self._consume(fault)
            if fault.kind == "Timeout":
                raise TcpError("timeout")
            code = IO_KIND_TO_CODE[fault.kind]
            raise TcpError(f"{code}: {fault.kind}: tcp {host}:{port}")
        return self.tcp_reply


def install_into_namespace(namespace: dict[str, Any], seam: HostSeam) -> None:
    """Wire the text and chunked byte seams into a compiled ``std:io`` namespace."""
    result = namespace["_Result"]

    def read_text(path: str):
        try:
            return result.from_ok(seam.read_text(path))
        except IoError as error:
            return result.from_err(str(error))

    def write_text(path: str, contents: str):
        try:
            seam.write_text(path, contents)
            return result.from_ok(None)
        except IoError as error:
            return result.from_err(str(error))

    def read_bytes(path: str, offset: int, size: int):
        try:
            return result.from_ok(list(seam.read_bytes(path, offset, size)))
        except IoError as error:
            return result.from_err(str(error))

    def write_bytes(path: str, offset: int, data: Iterable[int]):
        try:
            seam.write_bytes(path, offset, data)
            return result.from_ok(None)
        except IoError as error:
            return result.from_err(str(error))

    def tcp_exchange(host: str, port: int, request: str, timeout_ms: int):
        try:
            reply = seam.tcp_exchange(host, port, request, timeout_ms)
            return result.from_ok(reply)
        except TcpError as error:
            return result.from_err(str(error))

    namespace["__fs_read_text"] = read_text
    namespace["__fs_write_text"] = write_text
    namespace["__fs_read_bytes"] = read_bytes
    namespace["__fs_write_bytes"] = write_bytes
    namespace["__tcp_exchange"] = tcp_exchange
