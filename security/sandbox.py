"""Honest, dependency-free reference foundations for sandbox pillars 71-80.

This module deliberately separates two kinds of behaviour:

* Pure-Python semantics that really work here: policy validation, deterministic
  fuel accounting, bit-level taint propagation, fat-pointer checks,
  best-effort byte zeroization, and a violation journal.
* Hardware/OS primitives that pure Python cannot provide.  Those APIs emit
  declarative plans and reject every execution boundary with ``E007``.  A plan
  is documentation for a future native implementation, never enforcement.

No function in this module installs a signal handler, writes a protection key
register, generates eBPF bytecode, mprotects memory, or injects a CPU barrier.
The shared ``PillarError`` codes (E001-E008) are the only failure surface.
"""

from __future__ import annotations

import array
import builtins
import hashlib
import operator
import os
import re
import sys
from collections.abc import Callable, Iterable, Mapping
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Final, NoReturn

from _compat import Self
from runtime.diagnostics import PillarError

REFERENCE_CAVEAT: Final[str] = (
    "Reference model only: this Python module provides no hardware-enforced "
    "isolation and no zero-cost guarantee."
)
ZEROIZATION_CAVEAT: Final[str] = (
    "Best-effort Python mutation only: CPython copies, interpreter buffering, "
    "and dead-storage elimination are not controlled."
)
DYNAMIC_CODE_SINKS: Final[frozenset[str]] = frozenset({"exec", "eval", "compile"})
POLICY_SINKS: Final[frozenset[str]] = frozenset(
    {
        "path",
        "url",
        "sql",
        "shell",
        "html",
        "json",
        "js",
        "regex",
        "log",
        "module",
        "ffi",
        "deserialize",
        "exception",
        "panic",
        "debug",
        "fuzz",
        "tool",
    }
)
TAINT_SOURCE_KINDS: Final[frozenset[str]] = frozenset(
    {"env", "argv", "file", "http", "llm", "browser", "user", "secret", "generic"}
)
TAINT_RISKS: Final[tuple[str, ...]] = ("low", "medium", "high", "critical")
DEFAULT_TAINT_BUDGET: Final[int] = 64
SECURITY_DOC: Final[str] = "SECURITY.md#hardware-plan-reference-modules"

_VALID_PERMISSIONS: Final[frozenset[str]] = frozenset({"rw", "ro", "none"})
_RECOVERY_STRATEGIES: Final[frozenset[str]] = frozenset(
    {"fallback", "skip", "retry", "abort"}
)
_SPECTRE_PLACEMENTS: Final[dict[str, str]] = {
    "bounds-check": "after-bounds-check",
    "indirect-branch": "before-indirect-call",
    "store-to-load": "between-store-and-load",
    "load-value": "after-load",
}
_VALID_BARRIERS: Final[frozenset[str]] = frozenset({"lfence", "sfence", "mfence"})
_CONSTRAINT_RE: Final[re.Pattern[str]] = re.compile(
    r"^[A-Za-z_][A-Za-z0-9_]*\s*(?:==|!=|<=|>=|<|>)\s*(?:-?\d+|[A-Za-z_][A-Za-z0-9_]*)$"
)


# ---------------------------------------------------------------------------
# Location and error plumbing
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SourceLocation:
    """Exact AST character span plus line/column, carried into diagnostics."""

    span: tuple[int, int] | None = None
    line: int = 0
    col: int = 0

    def resolve(
        self,
        *,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> SourceLocation:
        """Overlay explicit arguments on the stored location."""
        if span is None and line is None and col is None:
            return self
        return _location(
            self.span if span is None else span,
            self.line if line is None else line,
            self.col if col is None else col,
        )


def _fail(
    code: str,
    message: str,
    *,
    span: tuple[int, int] | None = None,
    line: int = 0,
    col: int = 0,
    reason: str | None = None,
    help_text: str | None = None,
    note: str | None = None,
) -> NoReturn:
    raise PillarError(
        code,
        message,
        reason=reason,
        help_text=help_text,
        note=note,
        line=line,
        col=col,
        span=span,
    )


def _location(
    span: tuple[int, int] | None = None,
    line: int = 0,
    col: int = 0,
) -> SourceLocation:
    if type(line) is not int or line < 0:
        _fail("E003", "line must be a non-negative integer", line=0, col=0)
    if type(col) is not int or col < 0:
        _fail("E003", "col must be a non-negative integer", line=line, col=0)
    if span is not None:
        if type(span) is not tuple or len(span) != 2:
            _fail("E003", "span must be a (start, end) tuple", line=line, col=col)
        start, end = span
        if type(start) is not int or type(end) is not int or start < 0 or end < start:
            _fail(
                "E003",
                "span must contain non-negative integers with start <= end",
                line=line,
                col=col,
            )
    return SourceLocation(span=span, line=line, col=col)


def _require_bool(value: Any, name: str, loc: SourceLocation) -> bool:
    if type(value) is not bool:
        _fail(
            "E003", f"{name} must be a bool", span=loc.span, line=loc.line, col=loc.col
        )
    return value


def _require_int(
    value: Any,
    name: str,
    loc: SourceLocation,
    *,
    minimum: int | None = None,
    maximum: int | None = None,
    code: str = "E003",
) -> int:
    if type(value) is not int:
        _fail(code, f"{name} must be an int", span=loc.span, line=loc.line, col=loc.col)
    if minimum is not None and value < minimum:
        _fail(
            code,
            f"{name} must be >= {minimum}",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    if maximum is not None and value > maximum:
        _fail(
            code,
            f"{name} must be <= {maximum}",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    return value


def _require_str(
    value: Any,
    name: str,
    loc: SourceLocation,
    *,
    nonempty: bool = True,
    identifier: bool = False,
    code: str = "E003",
) -> str:
    if type(value) is not str:
        _fail(code, f"{name} must be a str", span=loc.span, line=loc.line, col=loc.col)
    if nonempty and not value:
        _fail(
            code, f"{name} must not be empty", span=loc.span, line=loc.line, col=loc.col
        )
    if identifier and not value.isidentifier():
        _fail(
            code,
            f"{name} must be an identifier",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    return value


def _require_iterable(value: Any, name: str, loc: SourceLocation) -> tuple[Any, ...]:
    if isinstance(value, (str, bytes, bytearray, memoryview)):
        _fail(
            "E003",
            f"{name} must be a non-string iterable",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    try:
        return tuple(value)
    except Exception as error:
        _fail(
            "E003",
            f"{name} must be iterable",
            reason=f"{type(error).__name__}: {error}",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )


def _require_mapping(value: Any, name: str, loc: SourceLocation) -> Mapping[Any, Any]:
    if not isinstance(value, Mapping):
        _fail(
            "E003",
            f"{name} must be a mapping",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    return value


def _reject_hardware(
    primitive: str,
    loc: SourceLocation,
    *,
    detail: str | None = None,
) -> NoReturn:
    _fail(
        "E007",
        f"{primitive} is not enforceable in this Python reference model",
        reason=detail
        or f"{primitive} requires platform primitives unavailable to Python",
        help_text=(
            "consume the declarative plan outside this module; do not treat the "
            "plan as enforcement"
        ),
        note="hardware execution boundary",
        span=loc.span,
        line=loc.line,
        col=loc.col,
    )


def _digest(*parts: str) -> str:
    payload = "|".join(parts).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


class SandboxPlan:
    """Shared surface for declarative hardware plans.

    Every plan carries ``location`` and ``caveat`` and refuses real execution
    through ``execute()`` with ``E007``.  ``executable`` is always false: a
    plan is documentation for a future native implementation, not enforcement.
    """

    __slots__ = ()
    location: SourceLocation
    caveat: str

    @property
    def executable(self) -> bool:
        return False

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dict of this plan's recorded fields."""
        return asdict(self)

    def execute(self) -> NoReturn:  # pragma: no cover - overridden by plans
        raise NotImplementedError

    def validate(self) -> None:
        """Re-check invariants independently of the factory functions."""
        return

    def explain(self) -> str:
        """Say why real execution is refused and where the limits are written."""
        return (
            f"{type(self).__name__} is declarative only: execution is refused "
            f"with E007. {self.caveat} See {SECURITY_DOC}."
        )

    def native_requirements(self) -> tuple[str, ...]:
        """List what a native implementation needs to enforce this plan."""
        return ()

    def python_limitations(self) -> tuple[str, ...]:
        """List what this pure-Python module cannot enforce."""
        return (
            "Python code runs inside the same address space and cannot install "
            "this boundary by itself",
        )


# ---------------------------------------------------------------------------
# 71. mprotect heap isolation plan
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class HeapRegionSpec:
    name: str
    size: int
    permissions: str = "rw"
    alignment: int = 1


@dataclass(frozen=True, slots=True)
class MprotectRegion:
    name: str
    base: int
    size: int
    permissions: str
    guard_before: tuple[int, int] | None
    guard_after: tuple[int, int] | None


@dataclass(frozen=True, slots=True, repr=False)
class MprotectIsolationPlan(SandboxPlan):
    regions: tuple[MprotectRegion, ...]
    page_size: int
    guard_pages: int
    total_layout: int
    location: SourceLocation
    caveat: str = REFERENCE_CAVEAT
    max_layout: int = 1 << 48

    def summary(self) -> str:
        return (
            f"MprotectIsolationPlan({len(self.regions)} regions, "
            f"{self.total_layout} bytes)"
        )

    __repr__ = summary

    def execute(self) -> NoReturn:
        _reject_hardware("mprotect guard pages", self.location)

    def apply(self) -> NoReturn:
        self.execute()

    def __post_init__(self) -> None:
        if self.caveat != REFERENCE_CAVEAT:
            _fail(
                "E003",
                "caveat must equal REFERENCE_CAVEAT",
                span=self.location.span,
                line=self.location.line,
                col=self.location.col,
            )

    def validate(self) -> None:
        loc = self.location
        if (
            type(self.page_size) is not int
            or self.page_size < 1
            or self.page_size & (self.page_size - 1)
        ):
            _fail(
                "E003",
                "page_size must be a power of two",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        if type(self.guard_pages) is not int or self.guard_pages < 1:
            _fail(
                "E003",
                "guard_pages must be >= 1",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        if not self.regions:
            _fail(
                "E003",
                "regions must not be empty",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        names = [region.name for region in self.regions]
        if len(set(names)) != len(names):
            _fail(
                "E003",
                "region names must be unique",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        for region in self.regions:
            if (
                not isinstance(region.permissions, str)
                or region.permissions not in _VALID_PERMISSIONS
            ):
                _fail(
                    "E003",
                    f"unknown permissions {region.permissions!r}",
                    span=loc.span,
                    line=loc.line,
                    col=loc.col,
                )
            if (
                type(region.size) is not int
                or region.size < 1
                or region.size % self.page_size
            ):
                _fail(
                    "E003",
                    "region size must be a positive page multiple",
                    span=loc.span,
                    line=loc.line,
                    col=loc.col,
                )
        if type(self.total_layout) is not int or self.total_layout < sum(
            region.size for region in self.regions
        ):
            _fail(
                "E003",
                "total_layout is smaller than the sum of regions",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        if type(self.max_layout) is not int or self.max_layout < 1:
            _fail(
                "E001",
                "max_layout must be a positive integer",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        if self.total_layout > self.max_layout:
            _fail(
                "E001",
                "layout exceeds max_layout",
                reason=f"total_layout {self.total_layout} exceeds {self.max_layout}",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )

    def native_requirements(self) -> tuple[str, ...]:
        return (
            "an OS virtual-memory API such as mmap/mprotect with page alignment",
            "guard pages placed before and after each region with no access",
            "a fault handler for accesses into a guard page",
        )

    def python_limitations(self) -> tuple[str, ...]:
        return (
            "Python cannot reserve or protect virtual memory",
            "Python cannot make a guard-page fault terminate the process safely",
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        loc = SourceLocation(**data["location"])
        regions = tuple(MprotectRegion(**item) for item in data["regions"])
        plan = cls(
            regions=regions,
            page_size=data["page_size"],
            guard_pages=data["guard_pages"],
            total_layout=data["total_layout"],
            location=loc,
            caveat=data.get("caveat", REFERENCE_CAVEAT),
            max_layout=data.get("max_layout", 1 << 48),
        )
        plan.validate()
        return plan


def _coerce_heap_region(item: Any, loc: SourceLocation, index: int) -> HeapRegionSpec:
    label = f"regions[{index}]"
    if isinstance(item, HeapRegionSpec):
        item = {
            "name": item.name,
            "size": item.size,
            "permissions": item.permissions,
            "alignment": item.alignment,
        }
    if isinstance(item, Mapping):
        allowed = {"name", "size", "permissions", "alignment"}
        unknown = set(item) - allowed
        if unknown:
            _fail(
                "E003",
                f"{label} has unknown keys: {sorted(unknown)}",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        name = _require_str(item.get("name"), f"{label}.name", loc, identifier=True)
        # A missing required key arrives as None and is rejected by the same
        # field validator, so it reports that field's code (E001 for size).
        size = _require_int(
            item.get("size"), f"{label}.size", loc, minimum=1, code="E001"
        )
        permissions = item.get("permissions", "rw")
        alignment = item.get("alignment", 1)
    elif isinstance(item, (tuple, list)):
        if not 2 <= len(item) <= 4:
            _fail(
                "E003",
                f"{label} must be (name, size[, permissions[, alignment]])",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        name = _require_str(item[0], f"{label}.name", loc, identifier=True)
        size = _require_int(item[1], f"{label}.size", loc, minimum=1, code="E001")
        permissions = item[2] if len(item) >= 3 else "rw"
        alignment = item[3] if len(item) == 4 else 1
    else:
        _fail(
            "E003",
            f"{label} must be a HeapRegionSpec, mapping, or tuple",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    permissions = _require_str(permissions, f"{label}.permissions", loc)
    if permissions not in _VALID_PERMISSIONS:
        _fail(
            "E003",
            f"{label}.permissions must be one of {sorted(_VALID_PERMISSIONS)}",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    alignment = _require_int(
        alignment, f"{label}.alignment", loc, minimum=1, code="E001"
    )
    if alignment & (alignment - 1):
        _fail(
            "E001",
            f"{label}.alignment must be a power of two",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    return HeapRegionSpec(
        name=name, size=size, permissions=permissions, alignment=alignment
    )


def sandbox_mprotect_heap_isolate(
    regions: Iterable[Any],
    *,
    page_size: int = 4096,
    guard_pages: int = 1,
    max_layout: int = 1 << 48,
    span: tuple[int, int] | None = None,
    line: int = 0,
    col: int = 0,
    execute: bool = False,
) -> MprotectIsolationPlan:
    """Validate a heap-isolation policy and return a declarative plan.

    Setting ``execute=True`` asks for real ``mprotect`` guard pages and is
    uniformly rejected with ``E007``.  The returned layout is arithmetic only;
    it does not reserve or protect any memory.
    """
    loc = _location(span, line, col)
    _require_bool(execute, "execute", loc)
    page_size = _require_int(page_size, "page_size", loc, minimum=1, code="E001")
    if page_size & (page_size - 1):
        _fail(
            "E001",
            "page_size must be a power of two",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    guard_pages = _require_int(guard_pages, "guard_pages", loc, minimum=1)
    max_layout = _require_int(
        max_layout, "max_layout", loc, minimum=page_size, code="E001"
    )
    specs = tuple(
        _coerce_heap_region(item, loc, index)
        for index, item in enumerate(_require_iterable(regions, "regions", loc))
    )
    if not specs:
        _fail(
            "E003",
            "regions must contain at least one region",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    names = [spec.name for spec in specs]
    if len(set(names)) != len(names):
        _fail(
            "E003",
            "region names must be unique",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )

    guard_size = guard_pages * page_size
    cursor = 0
    measured: list[tuple[HeapRegionSpec, int, int, tuple[int, int]]] = []
    for spec in specs:
        guard_start = cursor
        cursor += guard_size
        if cursor > max_layout:
            _fail(
                "E001",
                "layout exceeds max_layout",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        base = cursor
        if spec.alignment > 1:
            base = ((base + spec.alignment - 1) // spec.alignment) * spec.alignment
        size = ((spec.size + page_size - 1) // page_size) * page_size
        end = base + size
        if end > max_layout:
            _fail(
                "E001",
                "layout exceeds max_layout",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        measured.append((spec, base, size, (guard_start, base)))
        cursor = end
    trailing_start = cursor
    cursor += guard_size
    if cursor > max_layout:
        _fail(
            "E001",
            "layout exceeds max_layout",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )

    layout: list[MprotectRegion] = []
    for index, (spec, base, size, guard_before) in enumerate(measured):
        guard_after = (
            measured[index + 1][3]
            if index + 1 < len(measured)
            else (trailing_start, cursor)
        )
        layout.append(
            MprotectRegion(
                name=spec.name,
                base=base,
                size=size,
                permissions=spec.permissions,
                guard_before=guard_before,
                guard_after=guard_after,
            )
        )
    plan = MprotectIsolationPlan(
        regions=tuple(layout),
        page_size=page_size,
        guard_pages=guard_pages,
        total_layout=cursor,
        location=loc,
        max_layout=max_layout,
    )
    if execute:
        plan.execute()
    return plan


# ---------------------------------------------------------------------------
# 72. Declarative syscall allowlist (eBPF / Seatbelt plans)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SyscallRule:
    name: str
    action: str = "allow"
    number: int | None = None
    constraints: tuple[str, ...] = ()

    def render(self) -> str:
        number = "symbolic" if self.number is None else str(self.number)
        return f"{self.action}:{self.name}:{number}:{','.join(self.constraints)}"


@dataclass(frozen=True, slots=True, repr=False)
class SyscallAllowlistPlan(SandboxPlan):
    rules: tuple[SyscallRule, ...]
    default_action: str
    digest: str
    location: SourceLocation
    caveat: str = REFERENCE_CAVEAT

    def summary(self) -> str:
        return (
            f"SyscallAllowlistPlan({len(self.rules)} rules, "
            f"default={self.default_action})"
        )

    __repr__ = summary

    def emit(self) -> tuple[SyscallRule, ...]:
        """Return the portable declarative allowlist; no bytecode is produced."""
        return self.rules

    def to_bpf(self) -> NoReturn:
        _reject_hardware(
            "eBPF bytecode generation",
            self.location,
            detail="no eBPF program is generated or loaded by this Python module",
        )

    def to_seatbelt(self) -> NoReturn:
        _reject_hardware(
            "Seatbelt profile generation",
            self.location,
            detail="no macOS sandbox profile is generated or applied",
        )

    def execute(self) -> NoReturn:
        self.to_bpf()

    def __post_init__(self) -> None:
        if self.caveat != REFERENCE_CAVEAT:
            _fail(
                "E003",
                "caveat must equal REFERENCE_CAVEAT",
                span=self.location.span,
                line=self.location.line,
                col=self.location.col,
            )

    def validate(self) -> None:
        loc = self.location
        if not isinstance(self.default_action, str) or self.default_action not in {
            "allow",
            "deny",
        }:
            _fail(
                "E003",
                "default_action must be 'allow' or 'deny'",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        names = [rule.name for rule in self.rules]
        if len(set(names)) != len(names):
            _fail(
                "E003",
                "rule names must be unique",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        for rule in self.rules:
            if not isinstance(rule.name, str) or not rule.name.isidentifier():
                _fail(
                    "E003",
                    "rule name must be an identifier",
                    span=loc.span,
                    line=loc.line,
                    col=loc.col,
                )
            if not isinstance(rule.action, str) or rule.action not in {"allow", "deny"}:
                _fail(
                    "E003",
                    "rule action must be 'allow' or 'deny'",
                    span=loc.span,
                    line=loc.line,
                    col=loc.col,
                )
            if rule.number is not None and (
                type(rule.number) is not int or rule.number < 0
            ):
                _fail(
                    "E003",
                    "rule number must be a non-negative integer",
                    span=loc.span,
                    line=loc.line,
                    col=loc.col,
                )
            for index, constraint in enumerate(rule.constraints):
                if not isinstance(constraint, str) or not _CONSTRAINT_RE.fullmatch(
                    constraint
                ):
                    _fail(
                        "E003",
                        f"constraints[{index}] is not a portable predicate",
                        span=loc.span,
                        line=loc.line,
                        col=loc.col,
                    )
        expected = _digest(self.default_action, *(rule.render() for rule in self.rules))
        if self.digest != expected:
            _fail(
                "E003",
                "digest does not match the recorded rules",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )

    def native_requirements(self) -> tuple[str, ...]:
        return (
            "a seccomp-bpf compiler and loader on Linux, or a Seatbelt profile compiler on macOS",
            "a syscall-number table for the target architecture",
            "an installed filter that survives execve with no_new_privs",
        )

    def python_limitations(self) -> tuple[str, ...]:
        return (
            "Python cannot generate or load eBPF bytecode",
            "Python cannot install a process-wide syscall filter",
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        loc = SourceLocation(**data["location"])
        rules = tuple(SyscallRule(**item) for item in data["rules"])
        plan = cls(
            rules=rules,
            default_action=data["default_action"],
            digest=data["digest"],
            location=loc,
            caveat=data.get("caveat", REFERENCE_CAVEAT),
        )
        plan.validate()
        return plan


def _coerce_constraints(value: Any, loc: SourceLocation) -> tuple[str, ...]:
    result: list[str] = []
    for index, item in enumerate(_require_iterable(value, "constraints", loc)):
        text = _require_str(item, f"constraints[{index}]", loc)
        if not _CONSTRAINT_RE.fullmatch(text):
            _fail(
                "E003",
                f"constraints[{index}] is not a portable predicate",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        result.append(text)
    return tuple(result)


def _coerce_syscall_rule(
    item: Any,
    loc: SourceLocation,
    index: int,
    *,
    action_default: str = "allow",
) -> SyscallRule:
    label = f"rules[{index}]"
    if isinstance(item, SyscallRule):
        item = {
            "name": item.name,
            "action": item.action,
            "number": item.number,
            "constraints": item.constraints,
        }
    if isinstance(item, str):
        name = _require_str(item, label, loc, identifier=True)
        return SyscallRule(name=name, action=action_default)
    if isinstance(item, Mapping):
        allowed = {"name", "action", "number", "constraints"}
        unknown = set(item) - allowed
        if unknown:
            _fail(
                "E003",
                f"{label} has unknown keys: {sorted(unknown)}",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        name = _require_str(item.get("name"), f"{label}.name", loc, identifier=True)
        action = item.get("action", action_default)
        number = item.get("number")
        constraints = _coerce_constraints(item.get("constraints", ()), loc)
    elif isinstance(item, (tuple, list)):
        if not 1 <= len(item) <= 4:
            _fail(
                "E003",
                f"{label} must have between 1 and 4 fields",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        name = _require_str(item[0], f"{label}.name", loc, identifier=True)
        action: Any = action_default
        number: Any = None
        constraints: tuple[str, ...] = ()
        if len(item) >= 2:
            second = item[1]
            if type(second) is str:
                action = second
            elif type(second) is int:
                number = second
                if len(item) > 2:
                    _fail(
                        "E003",
                        f"{label} cannot combine a syscall number with later "
                        "fields; write (name, action, number[, constraints])",
                        span=loc.span,
                        line=loc.line,
                        col=loc.col,
                    )
            else:
                _fail(
                    "E003",
                    f"{label} second field must be an action or syscall number",
                    span=loc.span,
                    line=loc.line,
                    col=loc.col,
                )
        if len(item) >= 3:
            number = item[2]
        if len(item) == 4:
            constraints = _coerce_constraints(item[3], loc)
    else:
        _fail(
            "E003",
            f"{label} must be a SyscallRule, str, mapping, or tuple",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )

    action = _require_str(action, f"{label}.action", loc)
    if action not in {"allow", "deny"}:
        _fail(
            "E003",
            f"{label}.action must be 'allow' or 'deny'",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    if number is not None:
        number = _require_int(number, f"{label}.number", loc, minimum=0, code="E001")
    return SyscallRule(
        name=name,
        action=action,
        number=number,
        constraints=constraints,
    )


def sandbox_ebpf_syscall_synthesize(
    allow: Iterable[Any],
    *,
    deny: Iterable[Any] = (),
    default_action: str = "deny",
    span: tuple[int, int] | None = None,
    line: int = 0,
    col: int = 0,
    execute: bool = False,
) -> SyscallAllowlistPlan:
    """Synthesize a deterministic, architecture-independent allowlist plan.

    Items in ``deny`` default to deny rules, and any explicit deny rule (in
    either ``allow`` or ``deny``) overrides an allow rule of the same name.
    Real eBPF or Seatbelt emission is rejected with ``E007``; only the
    declarative rules are produced here.
    """
    loc = _location(span, line, col)
    _require_bool(execute, "execute", loc)
    default_action = _require_str(default_action, "default_action", loc)
    if default_action not in {"allow", "deny"}:
        _fail(
            "E003",
            "default_action must be 'allow' or 'deny'",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    allow_rules = tuple(
        _coerce_syscall_rule(item, loc, index)
        for index, item in enumerate(_require_iterable(allow, "allow", loc))
    )
    deny_rules = tuple(
        _coerce_syscall_rule(item, loc, index, action_default="deny")
        for index, item in enumerate(_require_iterable(deny, "deny", loc))
    )

    by_name: dict[str, SyscallRule] = {}
    for rule in allow_rules + deny_rules:
        prior = by_name.get(rule.name)
        if prior is None:
            by_name[rule.name] = rule
            continue
        if prior.number != rule.number or prior.constraints != rule.constraints:
            _fail(
                "E002",
                f"conflicting syscall rules for {rule.name!r}",
                reason=f"{prior.render()} versus {rule.render()}",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        # A deny rule always wins over an allow rule for the same call,
        # regardless of which list came first.
        if rule.action == "deny":
            by_name[rule.name] = rule

    rules = tuple(by_name[name] for name in sorted(by_name))
    plan = SyscallAllowlistPlan(
        rules=rules,
        default_action=default_action,
        digest=_digest(default_action, *(rule.render() for rule in rules)),
        location=loc,
    )
    if execute:
        plan.execute()
    return plan


# ---------------------------------------------------------------------------
# 73. PKU / MPK domain tokens
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class PkuDomainSpec:
    name: str
    pkey: int
    permissions: str = "rw"


@dataclass(frozen=True, slots=True)
class PkuDomainToken:
    name: str
    pkey: int
    permissions: str

    def render(self) -> str:
        return f"{self.name}:pkey={self.pkey}:{self.permissions}"


@dataclass(frozen=True, slots=True)
class PkuTransition:
    index: int
    source: str
    target: str
    token: PkuDomainToken


@dataclass(frozen=True, slots=True, repr=False)
class PkuDomainPlan(SandboxPlan):
    tokens: tuple[PkuDomainToken, ...]
    current: str
    transitions: tuple[PkuTransition, ...]
    location: SourceLocation
    caveat: str = REFERENCE_CAVEAT

    def summary(self) -> str:
        return (
            f"PkuDomainPlan({len(self.tokens)} domains, "
            f"{len(self.transitions)} transitions, current={self.current})"
        )

    __repr__ = summary

    def activate(self) -> NoReturn:
        _reject_hardware(
            "MPK/POE domain switching",
            self.location,
            detail="no protection-key register or POE state is written by Python",
        )

    def execute(self) -> NoReturn:
        self.activate()

    def __post_init__(self) -> None:
        if self.caveat != REFERENCE_CAVEAT:
            _fail(
                "E003",
                "caveat must equal REFERENCE_CAVEAT",
                span=self.location.span,
                line=self.location.line,
                col=self.location.col,
            )

    def validate(self) -> None:
        loc = self.location
        if not self.tokens:
            _fail(
                "E003",
                "domains must not be empty",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        names = [token.name for token in self.tokens]
        keys = [token.pkey for token in self.tokens]
        if len(set(names)) != len(names) or len(set(keys)) != len(keys):
            _fail(
                "E003",
                "domain names and pkeys must be unique",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        for token in self.tokens:
            if type(token.pkey) is not int or not 0 <= token.pkey <= 15:
                _fail(
                    "E003",
                    "pkey must be an integer in 0..15",
                    span=loc.span,
                    line=loc.line,
                    col=loc.col,
                )
            if (
                not isinstance(token.permissions, str)
                or token.permissions not in _VALID_PERMISSIONS
            ):
                _fail(
                    "E003",
                    f"unknown permissions {token.permissions!r}",
                    span=loc.span,
                    line=loc.line,
                    col=loc.col,
                )
        if self.current not in names:
            _fail(
                "E003",
                f"current domain {self.current!r} is not declared",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        active = names[0] if not self.transitions else self.transitions[0].source
        for index, transition in enumerate(self.transitions):
            if transition.index != index:
                _fail(
                    "E003",
                    "transition indexes must be sequential",
                    span=loc.span,
                    line=loc.line,
                    col=loc.col,
                )
            if transition.source != active or transition.source not in names:
                _fail(
                    "E003",
                    "transition chain does not line up",
                    span=loc.span,
                    line=loc.line,
                    col=loc.col,
                )
            if (
                transition.target not in names
                or transition.token.name != transition.target
            ):
                _fail(
                    "E003",
                    "transition target is not declared or does not match its token",
                    span=loc.span,
                    line=loc.line,
                    col=loc.col,
                )
            active = transition.target
        if active != self.current and self.transitions:
            _fail(
                "E003",
                "current domain does not match the final transition",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )

    def native_requirements(self) -> tuple[str, ...]:
        return (
            "CPU support for memory protection keys and per-thread PKRU state",
            "a WRPKRU/POE register write and a thread-local pkey allocation",
            "a trap for accesses that violate the active domain permissions",
        )

    def python_limitations(self) -> tuple[str, ...]:
        return (
            "Python cannot write PKRU or POE registers",
            "Python cannot switch hardware protection-key domains",
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        loc = SourceLocation(**data["location"])
        tokens = tuple(PkuDomainToken(**item) for item in data["tokens"])
        transitions = tuple(
            PkuTransition(
                index=item["index"],
                source=item["source"],
                target=item["target"],
                token=PkuDomainToken(**item["token"]),
            )
            for item in data["transitions"]
        )
        plan = cls(
            tokens=tokens,
            current=data["current"],
            transitions=transitions,
            location=loc,
            caveat=data.get("caveat", REFERENCE_CAVEAT),
        )
        plan.validate()
        return plan


def _coerce_pku_domain(item: Any, loc: SourceLocation, index: int) -> PkuDomainSpec:
    label = f"domains[{index}]"
    if isinstance(item, PkuDomainSpec):
        item = {
            "name": item.name,
            "pkey": item.pkey,
            "permissions": item.permissions,
        }
    if isinstance(item, Mapping):
        allowed = {"name", "pkey", "permissions"}
        unknown = set(item) - allowed
        if unknown:
            _fail(
                "E003",
                f"{label} has unknown keys: {sorted(unknown)}",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        name = _require_str(item.get("name"), f"{label}.name", loc, identifier=True)
        pkey = _require_int(item.get("pkey"), f"{label}.pkey", loc, code="E001")
        permissions = item.get("permissions", "rw")
    elif isinstance(item, (tuple, list)):
        if not 2 <= len(item) <= 3:
            _fail(
                "E003",
                f"{label} must be (name, pkey) or (name, pkey, permissions)",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        name = _require_str(item[0], f"{label}.name", loc, identifier=True)
        pkey = _require_int(item[1], f"{label}.pkey", loc, code="E001")
        permissions = item[2] if len(item) == 3 else "rw"
    else:
        _fail(
            "E003",
            f"{label} must be a PkuDomainSpec, mapping, or tuple",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    _require_int(pkey, f"{label}.pkey", loc, minimum=0, maximum=15, code="E001")
    permissions = _require_str(permissions, f"{label}.permissions", loc)
    if permissions not in _VALID_PERMISSIONS:
        _fail(
            "E003",
            f"{label}.permissions must be one of {sorted(_VALID_PERMISSIONS)}",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    return PkuDomainSpec(name=name, pkey=pkey, permissions=permissions)


def _coerce_edge(item: Any, loc: SourceLocation, label: str) -> tuple[str, str]:
    if isinstance(item, Mapping):
        source = item.get("source")
        target = item.get("target")
    elif isinstance(item, (tuple, list)) and len(item) == 2:
        source, target = item
    else:
        _fail(
            "E003",
            f"{label} must be a (source, target) pair",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    return (
        _require_str(source, f"{label}.source", loc, identifier=True),
        _require_str(target, f"{label}.target", loc, identifier=True),
    )


def sandbox_pku_mpk_domain_switch(
    domains: Iterable[Any],
    *,
    switches: Iterable[Any] = (),
    allowed_edges: Iterable[Any] = (),
    current: str | None = None,
    span: tuple[int, int] | None = None,
    line: int = 0,
    col: int = 0,
    execute: bool = False,
) -> PkuDomainPlan:
    """Simulate domain-token transitions and validate an explicit edge policy.

    The simulation is real bookkeeping; actual MPK/POE register switching is
    rejected with ``E007`` at ``execute=True`` or ``plan.activate()``.
    """
    loc = _location(span, line, col)
    _require_bool(execute, "execute", loc)
    specs = tuple(
        _coerce_pku_domain(item, loc, index)
        for index, item in enumerate(_require_iterable(domains, "domains", loc))
    )
    if not specs:
        _fail(
            "E003",
            "domains must contain at least one domain",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    names = [spec.name for spec in specs]
    keys = [spec.pkey for spec in specs]
    if len(set(names)) != len(names) or len(set(keys)) != len(keys):
        _fail(
            "E001",
            "domain names and protection keys must be unique",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    tokens = tuple(
        PkuDomainToken(name=spec.name, pkey=spec.pkey, permissions=spec.permissions)
        for spec in specs
    )
    token_by_name = {token.name: token for token in tokens}

    if current is None:
        active = names[0]
    else:
        active = _require_str(current, "current", loc, identifier=True)
    if active not in token_by_name:
        _fail(
            "E003",
            f"current domain {active!r} is not declared",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )

    allowed = tuple(
        _coerce_edge(item, loc, f"allowed_edges[{index}]")
        for index, item in enumerate(
            _require_iterable(allowed_edges, "allowed_edges", loc)
        )
    )
    allowed_set = set(allowed)
    for source, target in allowed:
        if source not in token_by_name or target not in token_by_name:
            _fail(
                "E003",
                f"allowed edge {source!r} -> {target!r} names an unknown domain",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )

    transitions: list[PkuTransition] = []
    for index, item in enumerate(_require_iterable(switches, "switches", loc)):
        source, target = _coerce_edge(item, loc, f"switches[{index}]")
        if source not in token_by_name or target not in token_by_name:
            _fail(
                "E003",
                f"switches[{index}] names an unknown domain",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        if source != active:
            _fail(
                "E002",
                f"switches[{index}] starts in {source!r} but simulation is in {active!r}",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        # An empty allowed_edges means all edges are permitted; pass a
        # non-empty list to restrict transitions to the listed edges.
        if allowed_set and (source, target) not in allowed_set:
            _fail(
                "E002",
                f"domain edge {source!r} -> {target!r} is not allowed",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        transitions.append(
            PkuTransition(
                index=index,
                source=source,
                target=target,
                token=token_by_name[target],
            )
        )
        active = target

    plan = PkuDomainPlan(
        tokens=tokens,
        current=active,
        transitions=tuple(transitions),
        location=loc,
    )
    if execute:
        plan.execute()
    return plan


# ---------------------------------------------------------------------------
# 74. Fat-pointer capability checks (real implementation)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TaggedCapability:
    """Fat pointer: allocation base, size, position, tag, and permissions.

    ``offset`` is a byte offset inside the allocation, or an element index when
    a caller uses the array-access path of ``sandbox_fat_pointer_bounds_verify``.
    ``permissions`` is one of ``rw``, ``ro``, or ``none``.
    """

    object_id: str
    base: int
    size: int
    offset: int = 0
    generation: int = 1
    alignment: int = 1
    permissions: str = "rw"

    def address(self) -> int:
        return self.base + self.offset

    def render(self) -> str:
        return (
            f"{self.object_id}@{self.address()}+{self.size}"
            f"#gen={self.generation}#align={self.alignment}"
        )

    def at(
        self,
        offset: int,
        *,
        span: tuple[int, int] | None = None,
        line: int = 0,
        col: int = 0,
    ) -> TaggedCapability:
        """Return a capability with a new offset; never widen the allocation."""
        loc = _location(span, line, col)
        value = _require_int(offset, "offset", loc, minimum=0, code="E001")
        if value > self.size:
            _fail(
                "E002",
                "capability offset exceeds the tagged allocation",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        address = self.base + value
        if self.alignment > 1 and address % self.alignment:
            _fail(
                "E001",
                "capability address violates its alignment tag",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        return TaggedCapability(
            object_id=self.object_id,
            base=self.base,
            size=self.size,
            offset=value,
            generation=self.generation,
            alignment=self.alignment,
            permissions=self.permissions,
        )

    def subslice(
        self,
        start: int,
        length: int,
        *,
        span: tuple[int, int] | None = None,
        line: int = 0,
        col: int = 0,
    ) -> TaggedCapability:
        """Return a re-based capability for ``[start, start + length)``.

        A subslice can only shrink the allocation, never widen it, and the new
        base address must keep the original alignment tag.
        """
        loc = _location(span, line, col)
        start = _require_int(start, "subslice start", loc, minimum=0, code="E001")
        length = _require_int(length, "subslice length", loc, minimum=1, code="E001")
        if start + length > self.size:
            _fail(
                "E002",
                "subslice exceeds the tagged allocation",
                reason=(f"start {start} + length {length} exceeds {self.size}"),
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        new_base = self.base + start
        if self.alignment > 1 and new_base % self.alignment:
            _fail(
                "E001",
                "subslice address violates its alignment tag",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        return TaggedCapability(
            object_id=self.object_id,
            base=new_base,
            size=length,
            offset=0,
            generation=self.generation,
            alignment=self.alignment,
            permissions=self.permissions,
        )

    def check_tag(
        self,
        epoch: CapabilityEpoch,
        *,
        span: tuple[int, int] | None = None,
        line: int = 0,
        col: int = 0,
    ) -> None:
        """Tag check before any get: object, liveness, and generation must match."""
        loc = _location(span, line, col)
        if epoch.object_id != self.object_id:
            _fail(
                "E002",
                "capability refers to a different object than its epoch",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        if not epoch.alive:
            _fail(
                "E002",
                "capability refers to a retired object",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        if epoch.generation != self.generation:
            _fail(
                "E002",
                "capability generation is stale",
                reason=(
                    f"capability {self.generation} versus epoch {epoch.generation}"
                ),
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )

    def reborrow(self) -> TaggedCapability:
        """Return a temporary borrow with the same address and generation."""
        return TaggedCapability(
            object_id=self.object_id,
            base=self.base,
            size=self.size,
            offset=self.offset,
            generation=self.generation,
            alignment=self.alignment,
            permissions=self.permissions,
        )

    def move(
        self,
        new_object_id: str,
        *,
        span: tuple[int, int] | None = None,
        line: int = 0,
        col: int = 0,
    ) -> TaggedCapability:
        """Change the owning object id without moving the address or generation."""
        loc = _location(span, line, col)
        _require_str(
            new_object_id, "capability.object_id", loc, identifier=True, code="E001"
        )
        return TaggedCapability(
            object_id=new_object_id,
            base=self.base,
            size=self.size,
            offset=self.offset,
            generation=self.generation,
            alignment=self.alignment,
            permissions=self.permissions,
        )

    def split(
        self,
        split_offset: int,
        *,
        span: tuple[int, int] | None = None,
        line: int = 0,
        col: int = 0,
    ) -> tuple[TaggedCapability, TaggedCapability]:
        """Split an unmoved allocation into two non-overlapping sub-capabilities."""
        loc = _location(span, line, col)
        if self.offset != 0:
            _fail(
                "E002",
                "cannot split a capability that has been moved",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        split_offset = _require_int(
            split_offset, "split offset", loc, minimum=1, code="E001"
        )
        if split_offset >= self.size:
            _fail(
                "E002",
                "split offset must be inside the tagged allocation",
                reason=f"split offset {split_offset} versus size {self.size}",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        left = self.subslice(0, split_offset, span=loc.span, line=loc.line, col=loc.col)
        right = self.subslice(
            split_offset,
            self.size - split_offset,
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
        return left, right

    def merge(
        self,
        other: TaggedCapability,
        *,
        span: tuple[int, int] | None = None,
        line: int = 0,
        col: int = 0,
    ) -> TaggedCapability:
        """Merge two adjacent capabilities of the same object and generation."""
        loc = _location(span, line, col)
        if not isinstance(other, TaggedCapability):
            _fail(
                "E003",
                "merge requires a TaggedCapability",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        if self.object_id != other.object_id:
            _fail(
                "E002",
                "cannot merge capabilities of different objects",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        if self.generation != other.generation:
            _fail(
                "E002",
                "cannot merge capabilities with different generations",
                reason=(f"capability {self.generation} versus {other.generation}"),
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        if self.alignment != other.alignment or self.permissions != other.permissions:
            _fail(
                "E002",
                "cannot merge capabilities with different tags or permissions",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        if self.offset != 0 or other.offset != 0:
            _fail(
                "E002",
                "cannot merge capabilities that have been moved",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        if self.base + self.size == other.base:
            base = self.base
        elif other.base + other.size == self.base:
            base = other.base
        else:
            _fail(
                "E002",
                "capabilities are not adjacent and cannot be merged",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        if self.alignment > 1 and base % self.alignment:
            _fail(
                "E001",
                "merged capability base violates its alignment tag",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        return TaggedCapability(
            object_id=self.object_id,
            base=base,
            size=self.size + other.size,
            offset=0,
            generation=self.generation,
            alignment=self.alignment,
            permissions=self.permissions,
        )

    def compare(self, other: TaggedCapability) -> bool:
        """Return True when both capabilities refer to the same live object."""
        if not isinstance(other, TaggedCapability):
            return False
        return (
            self.object_id == other.object_id
            and self.base == other.base
            and self.size == other.size
            and self.generation == other.generation
        )


@dataclass(frozen=True, slots=True)
class CapabilityEpoch:
    object_id: str
    generation: int
    alive: bool = True

    def is_alive(self) -> bool:
        return self.alive

    def retire(self) -> CapabilityEpoch:
        """Mark the object as freed while keeping its last generation."""
        return CapabilityEpoch(
            object_id=self.object_id, generation=self.generation, alive=False
        )

    def increment(self) -> CapabilityEpoch:
        """Return a reused object's epoch with a new generation."""
        return CapabilityEpoch(
            object_id=self.object_id, generation=self.generation + 1, alive=True
        )


@dataclass(frozen=True, slots=True)
class BoundsVerification:
    capability: TaggedCapability
    epoch: CapabilityEpoch
    address: int
    access_size: int
    result: str = "proved"

    def render(self) -> str:
        return (
            f"{self.capability.object_id}@{self.address}+{self.capability.size}"
            f" (gen {self.epoch.generation}) access {self.access_size} bytes: "
            f"{self.result}"
        )


def _validate_capability(
    cap: TaggedCapability, loc: SourceLocation, max_address: int
) -> None:
    _require_str(
        cap.object_id, "capability.object_id", loc, identifier=True, code="E001"
    )
    _require_int(cap.base, "capability.base", loc, minimum=0, code="E001")
    _require_int(cap.size, "capability.size", loc, minimum=1, code="E001")
    _require_int(cap.offset, "capability.offset", loc, minimum=0, code="E001")
    _require_int(cap.generation, "capability.generation", loc, minimum=1, code="E001")
    alignment = _require_int(
        cap.alignment, "capability.alignment", loc, minimum=1, code="E001"
    )
    if alignment & (alignment - 1):
        _fail(
            "E001",
            "capability.alignment must be a power of two",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    _require_str(cap.permissions, "capability.permissions", loc, code="E003")
    if cap.permissions not in _VALID_PERMISSIONS:
        _fail(
            "E003",
            f"capability.permissions must be one of {sorted(_VALID_PERMISSIONS)}",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    if cap.base + cap.size > max_address:
        _fail(
            "E001",
            "capability allocation exceeds max_address",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )


def _coerce_capability(item: Any, loc: SourceLocation) -> TaggedCapability:
    if isinstance(item, TaggedCapability):
        return item
    if isinstance(item, Mapping):
        allowed = {
            "object_id",
            "base",
            "size",
            "offset",
            "generation",
            "alignment",
            "permissions",
        }
        unknown = set(item) - allowed
        if unknown:
            _fail(
                "E003",
                f"capability has unknown keys: {sorted(unknown)}",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        return TaggedCapability(
            object_id=item.get("object_id"),
            base=item.get("base"),
            size=item.get("size"),
            offset=item.get("offset", 0),
            generation=item.get("generation", 1),
            alignment=item.get("alignment", 1),
            permissions=item.get("permissions", "rw"),
        )
    if isinstance(item, (tuple, list)) and 3 <= len(item) <= 7:
        fields = dict(
            zip(
                (
                    "object_id",
                    "base",
                    "size",
                    "offset",
                    "generation",
                    "alignment",
                    "permissions",
                ),
                item,
            )
        )
        return TaggedCapability(**fields)
    _fail(
        "E003",
        "capability must be a TaggedCapability, mapping, or 3-7 field tuple",
        span=loc.span,
        line=loc.line,
        col=loc.col,
    )


def _coerce_epoch(item: Any, loc: SourceLocation) -> CapabilityEpoch:
    if isinstance(item, CapabilityEpoch):
        return item
    if isinstance(item, Mapping):
        epoch = CapabilityEpoch(
            object_id=item.get("object_id"),
            generation=item.get("generation"),
            alive=item.get("alive", True),
        )
    elif isinstance(item, (tuple, list)) and 2 <= len(item) <= 3:
        epoch = CapabilityEpoch(
            object_id=item[0],
            generation=item[1],
            alive=item[2] if len(item) == 3 else True,
        )
    else:
        _fail(
            "E003",
            "epoch must be a CapabilityEpoch, mapping, or tuple",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    _require_str(epoch.object_id, "epoch.object_id", loc, identifier=True, code="E008")
    _require_int(epoch.generation, "epoch.generation", loc, minimum=1, code="E008")
    _require_bool(epoch.alive, "epoch.alive", loc)
    return epoch


def sandbox_fat_pointer_bounds_verify(
    capability: Any,
    epoch: Any,
    *,
    access_size: int = 1,
    max_address: int = 1 << 64,
    access_mode: str = "read",
    element_size: int | None = None,
    field_alignment: int = 1,
    span: tuple[int, int] | None = None,
    line: int = 0,
    col: int = 0,
) -> BoundsVerification:
    """Verify spatial, temporal, and permission safety of a tagged capability.

    Spatial failures (out-of-bounds, alignment, overflow), temporal failures
    (stale generation, retired object, wrong object), and permission failures
    (read-only write, no-access capability) are reported with ``PillarError``.
    Unlike the hardware pillars, these checks are real.

    Extra access modes:

    * Array access: pass ``element_size`` so ``capability.offset`` is an element
      index and ``access_size`` is the element size in bytes.
    * Struct field access: set ``capability.offset`` to the field offset and pass
      ``field_alignment`` to check the field's alignment requirement.
    * Slice access: verify a capability returned by ``TaggedCapability.subslice``;
      its ``size`` is the slice length.  ``access_size=0`` is allowed.
    """
    loc = _location(span, line, col)
    cap = _coerce_capability(capability, loc)
    current_epoch = _coerce_epoch(epoch, loc)
    access_size = _require_int(access_size, "access_size", loc, minimum=0)
    max_address = _require_int(max_address, "max_address", loc, minimum=1, code="E001")
    _require_str(access_mode, "access_mode", loc, code="E003")
    if access_mode not in {"read", "write"}:
        _fail(
            "E003",
            "access_mode must be 'read' or 'write'",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    field_alignment = _require_int(
        field_alignment, "field_alignment", loc, minimum=1, code="E001"
    )
    if field_alignment & (field_alignment - 1):
        _fail(
            "E001",
            "field_alignment must be a power of two",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    element_size_value = None
    if element_size is not None:
        element_size_value = _require_int(
            element_size, "element_size", loc, minimum=1, code="E001"
        )
    _validate_capability(cap, loc, max_address)

    if cap.permissions == "none":
        _fail(
            "E002",
            "capability has no access permissions",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    if access_mode == "write" and cap.permissions == "ro":
        _fail(
            "E002",
            "capability is read-only",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )

    cap.check_tag(current_epoch, span=loc.span, line=loc.line, col=loc.col)

    if element_size_value is None:
        effective_offset = cap.offset
    else:
        effective_offset = cap.offset * element_size_value
    address = cap.base + effective_offset
    if address + access_size > max_address:
        _fail(
            "E001",
            "access exceeds max_address",
            reason=(
                f"base {cap.base} + offset {effective_offset} + size "
                f"{access_size} exceeds {max_address}"
            ),
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    if effective_offset + access_size > cap.size:
        _fail(
            "E002",
            "capability access is outside the tagged allocation",
            reason=(
                f"offset {effective_offset} + size {access_size} exceeds {cap.size}"
            ),
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    if cap.alignment > 1 and address % cap.alignment:
        _fail(
            "E001",
            "capability address violates its alignment tag",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    if field_alignment > 1 and address % field_alignment:
        _fail(
            "E001",
            "field offset violates its alignment",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    return BoundsVerification(
        capability=cap,
        epoch=current_epoch,
        address=address,
        access_size=access_size,
    )


# ---------------------------------------------------------------------------
# 75. CFI shadow-stack plan
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class CfiTargetSpec:
    name: str
    return_sites: int
    signature: str = "()"

    def render(self) -> str:
        return f"{self.name}{self.signature}@{self.return_sites}"


@dataclass(frozen=True, slots=True)
class ShadowStackSlot:
    index: int
    target: str
    depth: int


@dataclass(frozen=True, slots=True, repr=False)
class CfiShadowStackPlan(SandboxPlan):
    mode: str
    targets: tuple[CfiTargetSpec, ...]
    slots: tuple[ShadowStackSlot, ...]
    digest: str
    location: SourceLocation
    caveat: str = REFERENCE_CAVEAT

    def summary(self) -> str:
        return (
            f"CfiShadowStackPlan(mode={self.mode}, {len(self.targets)} targets, "
            f"{len(self.slots)} slots)"
        )

    __repr__ = summary

    def install(self) -> NoReturn:
        _reject_hardware(
            "CFI shadow stack installation",
            self.location,
            detail="no CET/shadow-stack state can be configured from Python",
        )

    def execute(self) -> NoReturn:
        self.install()

    def __post_init__(self) -> None:
        if self.caveat != REFERENCE_CAVEAT:
            _fail(
                "E003",
                "caveat must equal REFERENCE_CAVEAT",
                span=self.location.span,
                line=self.location.line,
                col=self.location.col,
            )

    def validate(self) -> None:
        loc = self.location
        if self.mode not in {"forward", "return", "both"}:
            _fail(
                "E003",
                "mode must be 'forward', 'return', or 'both'",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        if not self.targets:
            _fail(
                "E003",
                "targets must not be empty",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        names = [target.name for target in self.targets]
        if len(set(names)) != len(names):
            _fail(
                "E003",
                "target names must be unique",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        for target in self.targets:
            if type(target.return_sites) is not int or target.return_sites < 0:
                _fail(
                    "E003",
                    "return_sites must be a non-negative integer",
                    span=loc.span,
                    line=loc.line,
                    col=loc.col,
                )
        expected_slots = sum(target.return_sites for target in self.targets)
        if len(self.slots) != expected_slots:
            _fail(
                "E003",
                "slot count does not match return sites",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        expected = _digest(self.mode, *(target.render() for target in self.targets))
        if self.digest != expected:
            _fail(
                "E003",
                "digest does not match the recorded targets",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )

    def native_requirements(self) -> tuple[str, ...]:
        return (
            "hardware shadow-stack or CET support and a kernel setup call",
            "compiler-inserted call/return markers for every protected target",
            "a control-protection fault handler for a shadow-stack mismatch",
        )

    def python_limitations(self) -> tuple[str, ...]:
        return (
            "Python cannot enable or configure a hardware shadow stack",
            "Python cannot add call/return checks to compiled code",
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        loc = SourceLocation(**data["location"])
        targets = tuple(CfiTargetSpec(**item) for item in data["targets"])
        slots = tuple(ShadowStackSlot(**item) for item in data["slots"])
        plan = cls(
            mode=data["mode"],
            targets=targets,
            slots=slots,
            digest=data["digest"],
            location=loc,
            caveat=data.get("caveat", REFERENCE_CAVEAT),
        )
        plan.validate()
        return plan


def _coerce_cfi_target(item: Any, loc: SourceLocation, index: int) -> CfiTargetSpec:
    label = f"targets[{index}]"
    if isinstance(item, CfiTargetSpec):
        item = {
            "name": item.name,
            "return_sites": item.return_sites,
            "signature": item.signature,
        }
    if isinstance(item, Mapping):
        allowed = {"name", "return_sites", "signature"}
        unknown = set(item) - allowed
        if unknown:
            _fail(
                "E003",
                f"{label} has unknown keys: {sorted(unknown)}",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        name = _require_str(item.get("name"), f"{label}.name", loc, identifier=True)
        return_sites = _require_int(
            item.get("return_sites"), f"{label}.return_sites", loc, minimum=0
        )
        signature = _require_str(item.get("signature", "()"), f"{label}.signature", loc)
    elif isinstance(item, (tuple, list)) and 2 <= len(item) <= 3:
        name = _require_str(item[0], f"{label}.name", loc, identifier=True)
        return_sites = _require_int(item[1], f"{label}.return_sites", loc, minimum=0)
        signature = (
            _require_str(item[2], f"{label}.signature", loc) if len(item) == 3 else "()"
        )
    else:
        _fail(
            "E003",
            f"{label} must be a CfiTargetSpec, mapping, or tuple",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    return CfiTargetSpec(name=name, return_sites=return_sites, signature=signature)


def sandbox_cfi_shadow_stack_emit(
    targets: Iterable[Any],
    *,
    mode: str = "both",
    span: tuple[int, int] | None = None,
    line: int = 0,
    col: int = 0,
    execute: bool = False,
) -> CfiShadowStackPlan:
    """Emit a deterministic shadow-stack slot plan for protected targets.

    No control-flow integrity state is installed.  ``plan.install()`` or
    ``execute=True`` reports ``E007`` rather than pretending to arm a shadow
    stack.
    """
    loc = _location(span, line, col)
    _require_bool(execute, "execute", loc)
    mode = _require_str(mode, "mode", loc)
    if mode not in {"forward", "return", "both"}:
        _fail(
            "E003",
            "mode must be 'forward', 'return', or 'both'",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    specs = tuple(
        _coerce_cfi_target(item, loc, index)
        for index, item in enumerate(_require_iterable(targets, "targets", loc))
    )
    if not specs:
        _fail(
            "E003",
            "targets must contain at least one function",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    names = [spec.name for spec in specs]
    if len(set(names)) != len(names):
        _fail(
            "E003",
            "target names must be unique",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    slots: list[ShadowStackSlot] = []
    for spec in specs:
        for depth in range(1, spec.return_sites + 1):
            slots.append(
                ShadowStackSlot(index=len(slots), target=spec.name, depth=depth)
            )
    plan = CfiShadowStackPlan(
        mode=mode,
        targets=specs,
        slots=tuple(slots),
        digest=_digest(mode, *(spec.render() for spec in specs)),
        location=loc,
    )
    if execute:
        plan.execute()
    return plan


# ---------------------------------------------------------------------------
# 76. Spectre barrier annotations
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class SpectreSite:
    name: str
    pattern: str


@dataclass(frozen=True, slots=True)
class BarrierAnnotation:
    index: int
    site: str
    pattern: str
    barrier: str
    placement: str


@dataclass(frozen=True, slots=True, repr=False)
class SpectreBarrierPlan(SandboxPlan):
    annotations: tuple[BarrierAnnotation, ...]
    location: SourceLocation
    caveat: str = REFERENCE_CAVEAT

    def summary(self) -> str:
        return f"SpectreBarrierPlan({len(self.annotations)} annotations)"

    __repr__ = summary

    def inject(self) -> NoReturn:
        _reject_hardware(
            "speculation barrier injection",
            self.location,
            detail="no CPU barrier instruction is emitted or executed by Python",
        )

    def execute(self) -> NoReturn:
        self.inject()

    def __post_init__(self) -> None:
        if self.caveat != REFERENCE_CAVEAT:
            _fail(
                "E003",
                "caveat must equal REFERENCE_CAVEAT",
                span=self.location.span,
                line=self.location.line,
                col=self.location.col,
            )

    def validate(self) -> None:
        loc = self.location
        if not self.annotations:
            _fail(
                "E003",
                "annotations must not be empty",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        sites = [annotation.site for annotation in self.annotations]
        if len(set(sites)) != len(sites):
            _fail(
                "E003",
                "site names must be unique",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        for index, annotation in enumerate(self.annotations):
            if annotation.index != index:
                _fail(
                    "E003",
                    "annotation indexes must be sequential",
                    span=loc.span,
                    line=loc.line,
                    col=loc.col,
                )
            if (
                not isinstance(annotation.barrier, str)
                or annotation.barrier not in _VALID_BARRIERS
            ):
                _fail(
                    "E003",
                    f"unknown barrier {annotation.barrier!r}",
                    span=loc.span,
                    line=loc.line,
                    col=loc.col,
                )
            if (
                not isinstance(annotation.pattern, str)
                or annotation.pattern not in _SPECTRE_PLACEMENTS
            ):
                _fail(
                    "E003",
                    f"unknown pattern {annotation.pattern!r}",
                    span=loc.span,
                    line=loc.line,
                    col=loc.col,
                )
            if annotation.placement != _SPECTRE_PLACEMENTS[annotation.pattern]:
                _fail(
                    "E003",
                    "placement does not match the pattern",
                    span=loc.span,
                    line=loc.line,
                    col=loc.col,
                )

    def native_requirements(self) -> tuple[str, ...]:
        return (
            "a CPU instruction set with architecture-specific speculation barriers",
            "code generation that inserts the selected barrier at each recorded placement",
            "a microarchitectural test that shows the gadget no longer speculates",
        )

    def python_limitations(self) -> tuple[str, ...]:
        return (
            "Python cannot emit or execute a CPU barrier instruction",
            "Python cannot change speculation state in another code path",
        )

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Self:
        loc = SourceLocation(**data["location"])
        annotations = tuple(BarrierAnnotation(**item) for item in data["annotations"])
        plan = cls(
            annotations=annotations,
            location=loc,
            caveat=data.get("caveat", REFERENCE_CAVEAT),
        )
        plan.validate()
        return plan


def _coerce_spectre_site(item: Any, loc: SourceLocation, index: int) -> SpectreSite:
    label = f"sites[{index}]"
    if isinstance(item, SpectreSite):
        site = item
    elif isinstance(item, Mapping):
        site = SpectreSite(
            name=item.get("name"),
            pattern=item.get("pattern"),
        )
    elif isinstance(item, (tuple, list)) and len(item) == 2:
        site = SpectreSite(name=item[0], pattern=item[1])
    else:
        _fail(
            "E003",
            f"{label} must be a SpectreSite, mapping, or (name, pattern) pair",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    _require_str(site.name, f"{label}.name", loc, identifier=True)
    _require_str(site.pattern, f"{label}.pattern", loc)
    if site.pattern not in _SPECTRE_PLACEMENTS:
        _fail(
            "E003",
            f"{label}.pattern must be one of {sorted(_SPECTRE_PLACEMENTS)}",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    return site


def sandbox_spectre_lfence_inject(
    sites: Iterable[Any],
    *,
    barrier: str = "lfence",
    span: tuple[int, int] | None = None,
    line: int = 0,
    col: int = 0,
    execute: bool = False,
) -> SpectreBarrierPlan:
    """Emit barrier annotations for Spectre-sensitive sites.

    The annotations are inert.  Injecting real barriers is rejected with
    ``E007``; no speculation state is changed.
    """
    loc = _location(span, line, col)
    _require_bool(execute, "execute", loc)
    barrier = _require_str(barrier, "barrier", loc)
    if barrier not in _VALID_BARRIERS:
        _fail(
            "E003",
            f"barrier must be one of {sorted(_VALID_BARRIERS)}",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    specs = tuple(
        _coerce_spectre_site(item, loc, index)
        for index, item in enumerate(_require_iterable(sites, "sites", loc))
    )
    if not specs:
        _fail(
            "E003",
            "sites must contain at least one site",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    names = [spec.name for spec in specs]
    if len(set(names)) != len(names):
        _fail(
            "E003",
            "site names must be unique",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    annotations = tuple(
        BarrierAnnotation(
            index=index,
            site=spec.name,
            pattern=spec.pattern,
            barrier=barrier,
            placement=_SPECTRE_PLACEMENTS[spec.pattern],
        )
        for index, spec in enumerate(specs)
    )
    plan = SpectreBarrierPlan(annotations=annotations, location=loc)
    if execute:
        plan.execute()
    return plan


# ---------------------------------------------------------------------------
# 77. Deterministic fuel meter (real implementation)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class FuelSnapshot:
    limit: int
    used: int
    remaining: int
    exhausted: bool


class FuelMeter:
    """A deterministic, replayable loop-fuel counter."""

    def __init__(self, limit: int, used: int, location: SourceLocation) -> None:
        self._limit = limit
        self._used = used
        self.location = location

    @property
    def limit(self) -> int:
        return self._limit

    @property
    def used(self) -> int:
        return self._used

    @property
    def remaining(self) -> int:
        return self._limit - self._used

    @property
    def exhausted(self) -> bool:
        return self.remaining == 0

    def snapshot(self) -> FuelSnapshot:
        return FuelSnapshot(
            limit=self._limit,
            used=self._used,
            remaining=self.remaining,
            exhausted=self.exhausted,
        )

    def consume(
        self,
        cost: int = 1,
        *,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> FuelSnapshot:
        """Atomically charge ``cost`` units; failed charges leave state intact."""
        loc = self.location.resolve(span=span, line=line, col=col)
        value = _require_int(cost, "cost", loc, minimum=0)
        if value > self.remaining:
            _fail(
                "E002",
                "fuel exhausted",
                reason=f"cost {value} exceeds remaining fuel {self.remaining}",
                help_text="reduce the loop bound or supply a larger fuel limit",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        self._used += value
        return self.snapshot()

    def consume_many(
        self,
        costs: Iterable[int],
        *,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> FuelSnapshot:
        """Atomically charge a batch of costs; a failure charges nothing."""
        loc = self.location.resolve(span=span, line=line, col=col)
        total = 0
        for index, cost in enumerate(_require_iterable(costs, "costs", loc)):
            total += _require_int(cost, f"costs[{index}]", loc, minimum=0)
        if total > self.remaining:
            _fail(
                "E002",
                "fuel exhausted",
                reason=f"cost {total} exceeds remaining fuel {self.remaining}",
                help_text="reduce the loop bound or supply a larger fuel limit",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        self._used += total
        return self.snapshot()

    def reset(
        self,
        *,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> FuelSnapshot:
        """Rewind the meter for a deterministic replay."""
        self.location.resolve(span=span, line=line, col=col)
        self._used = 0
        return self.snapshot()


def sandbox_deterministic_fuel_meter(
    limit: int,
    *,
    initial_used: int = 0,
    span: tuple[int, int] | None = None,
    line: int = 0,
    col: int = 0,
) -> FuelMeter:
    """Create a deterministic meter with an optional replay checkpoint."""
    loc = _location(span, line, col)
    value = _require_int(limit, "limit", loc, minimum=0)
    used = _require_int(initial_used, "initial_used", loc, minimum=0, maximum=value)
    return FuelMeter(limit=value, used=used, location=loc)


# ---------------------------------------------------------------------------
# 78. Bit-level taint tracking (real implementation)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class TaintedValue:
    value: Any
    taint: int = 0
    origins: tuple[str, ...] = ()

    @property
    def clean(self) -> bool:
        return self.taint == 0


@dataclass(frozen=True, slots=True)
class TaintSinkCheck:
    sink: str
    labels: tuple[str, ...]
    result: str = "allowed"


@dataclass(frozen=True, slots=True)
class TaintSourceSpec:
    name: str
    bit: int
    kind: str
    risk: str
    description: str = ""


@dataclass(frozen=True, slots=True)
class TaintReport:
    sources: tuple[TaintSourceSpec, ...]
    checks: tuple[TaintSinkCheck, ...]
    blocked: tuple[tuple[str, tuple[str, ...]], ...]
    budget: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "budget": self.budget,
            "sources": [asdict(source) for source in self.sources],
            "checks": [asdict(check) for check in self.checks],
            "blocked": [
                {"sink": sink, "labels": list(labels)} for sink, labels in self.blocked
            ],
        }

    def render(self) -> str:
        lines = [
            f"TaintReport: {len(self.sources)} sources, {len(self.checks)} allowed, "
            f"{len(self.blocked)} blocked, budget={self.budget}"
        ]
        for source in self.sources:
            lines.append(
                f"  source {source.name} bit={source.bit} "
                f"kind={source.kind} risk={source.risk}"
            )
        for check in self.checks:
            labels = ", ".join(check.labels)
            lines.append(f"  allowed {check.sink} [{labels}]")
        for sink, labels in self.blocked:
            names = ", ".join(labels)
            lines.append(f"  blocked {sink} <- [{names}]")
        return "\n".join(lines)


def _merge_origins(*groups: Iterable[str]) -> tuple[str, ...]:
    """Join provenance labels in order, without duplicates."""
    result: list[str] = []
    for group in groups:
        for name in group:
            if name not in result:
                result.append(name)
    return tuple(result)


def _add_all(*values: Any) -> Any:
    result = values[0]
    for value in values[1:]:
        result = result + value
    return result


def _mul_all(*values: Any) -> Any:
    result = values[0]
    for value in values[1:]:
        result = result * value
    return result


_OPERATORS: Final[dict[str, tuple[Callable[..., Any], int]]] = {
    "add": (_add_all, 0),
    "mul": (_mul_all, 0),
    "sub": (operator.sub, 2),
    "truediv": (operator.truediv, 2),
    "floordiv": (operator.floordiv, 2),
    "mod": (operator.mod, 2),
    "pow": (operator.pow, 2),
    "lshift": (operator.lshift, 2),
    "rshift": (operator.rshift, 2),
    "bitand": (operator.and_, 2),
    "bitor": (operator.or_, 2),
    "bitxor": (operator.xor, 2),
    "eq": (operator.eq, 2),
    "ne": (operator.ne, 2),
    "lt": (operator.lt, 2),
    "le": (operator.le, 2),
    "gt": (operator.gt, 2),
    "ge": (operator.ge, 2),
    "neg": (operator.neg, 1),
    "pos": (operator.pos, 1),
    "abs": (operator.abs, 1),
    "invert": (operator.invert, 1),
    "not_": (operator.not_, 1),
}


def _taint_bits(value: Any, loc: SourceLocation, seen: set[int] | None = None) -> int:
    active = set() if seen is None else seen
    identity = id(value)
    if identity in active:
        _fail(
            "E008",
            "cyclic container in taint state",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )
    if isinstance(value, TaintedValue):
        bits = _require_int(value.taint, "taint", loc, minimum=0, code="E008")
        active.add(identity)
        try:
            return bits | _taint_bits(value.value, loc, active)
        finally:
            active.discard(identity)
    if value is None or isinstance(
        value, (str, bytes, bytearray, int, float, complex, bool)
    ):
        return 0
    if isinstance(value, Mapping):
        active.add(identity)
        bits = 0
        for key, item in value.items():
            bits |= _taint_bits(key, loc, active) | _taint_bits(item, loc, active)
        active.discard(identity)
        return bits
    if isinstance(value, (tuple, list, set, frozenset)):
        active.add(identity)
        bits = 0
        for item in value:
            bits |= _taint_bits(item, loc, active)
        active.discard(identity)
        return bits
    return 0


class TaintEngine:
    """Deterministic bit-level taint propagation with dynamic-sink checks."""

    def __init__(
        self,
        labels: Mapping[str, int] | None = None,
        location: SourceLocation | None = None,
        *,
        policies: Mapping[str, Iterable[str]] | None = None,
        budget: int = DEFAULT_TAINT_BUDGET,
    ) -> None:
        self.location = location or SourceLocation()
        self._budget = _require_int(
            budget, "budget", self.location, minimum=1, code="E003"
        )
        self._labels: dict[str, int] = {}
        self._specs: dict[str, TaintSourceSpec] = {}
        self._policies: dict[str, frozenset[str]] = {}
        self._checks: list[TaintSinkCheck] = []
        self._blocked: list[tuple[str, tuple[str, ...]]] = []
        if labels is not None:
            mapping = _require_mapping(labels, "sources", self.location)
            for label, bit in mapping.items():
                name = _require_str(
                    label, "sources label", self.location, identifier=True, code="E008"
                )
                value = _require_int(
                    bit, f"sources[{name!r}]", self.location, minimum=1, code="E008"
                )
                if value & (value - 1):
                    _fail(
                        "E008",
                        f"taint bit for {name!r} is not a single bit",
                        span=self.location.span,
                        line=self.location.line,
                        col=self.location.col,
                    )
                if name in self._labels or value in self._labels.values():
                    _fail(
                        "E008",
                        "taint source labels and bits must be unique",
                        span=self.location.span,
                        line=self.location.line,
                        col=self.location.col,
                    )
                self._labels[name] = value
                self._specs[name] = TaintSourceSpec(
                    name=name, bit=value, kind="generic", risk="high"
                )
        if policies is not None:
            mapping = _require_mapping(policies, "policies", self.location)
            for sink, allowed in mapping.items():
                name = self._sink_name(sink, self.location)
                if name in DYNAMIC_CODE_SINKS:
                    _fail(
                        "E003",
                        f"dynamic-code sink {name!r} cannot be relaxed by policy",
                        span=self.location.span,
                        line=self.location.line,
                        col=self.location.col,
                    )
                if name in self._policies:
                    _fail(
                        "E003",
                        f"duplicate sink policy for {name!r}",
                        span=self.location.span,
                        line=self.location.line,
                        col=self.location.col,
                    )
                entries = _require_iterable(
                    allowed, f"policies[{name!r}]", self.location
                )
                self._policies[name] = frozenset(
                    _require_str(
                        entry,
                        f"policies[{name!r}] label",
                        self.location,
                        identifier=True,
                    )
                    for entry in entries
                )
        # Taint sources are bit masks, so the next free bit must be a power of
        # two; `max + 1` hands out 3 after a source with bit 2, which overlaps
        # bits 0 and 1 and corrupts attribution.
        # Invariant: _next_bit is always a power of two greater than every
        # assigned source bit, so `source()` never reuses a bit.
        highest = max(self._labels.values(), default=0)
        self._next_bit = 1 << highest.bit_length() if highest else 1

    @property
    def sources(self) -> tuple[tuple[str, int], ...]:
        return tuple(sorted(self._labels.items(), key=lambda item: item[1]))

    @property
    def budget(self) -> int:
        return self._budget

    def _alloc_bit(self) -> int:
        used = set(self._labels.values())
        bit = self._next_bit
        while bit in used:
            bit <<= 1
        self._next_bit = bit << 1
        return bit

    def _auto_source(self, name: str, *, kind: str, risk: str, description: str) -> int:
        existing = self._specs.get(name)
        if existing is not None:
            return existing.bit
        bit = self._labels.get(name)
        if bit is None:
            bit = self._alloc_bit()
            self._labels[name] = bit
        self._specs[name] = TaintSourceSpec(
            name=name, bit=bit, kind=kind, risk=risk, description=description
        )
        return bit

    def register_source(
        self,
        name: str,
        *,
        kind: str = "generic",
        risk: str = "high",
        description: str = "",
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> int:
        """Register a taint source with kind, risk level and description."""
        loc = self.location.resolve(span=span, line=line, col=col)
        label = _require_str(name, "name", loc, identifier=True)
        kind_value = _require_str(kind, "kind", loc)
        if kind_value not in TAINT_SOURCE_KINDS:
            _fail(
                "E003",
                f"unknown taint source kind {kind_value!r}",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        risk_value = _require_str(risk, "risk", loc)
        if risk_value not in TAINT_RISKS:
            _fail(
                "E003",
                f"unknown taint risk {risk_value!r}",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        text = _require_str(description, "description", loc, nonempty=False)
        existing = self._specs.get(label)
        if existing is not None:
            if (
                existing.kind,
                existing.risk,
                existing.description,
            ) != (kind_value, risk_value, text):
                _fail(
                    "E003",
                    f"taint source {label!r} is already registered with other metadata",
                    span=loc.span,
                    line=loc.line,
                    col=loc.col,
                )
            return existing.bit
        return self._auto_source(
            label, kind=kind_value, risk=risk_value, description=text
        )

    def source_specs(self) -> tuple[TaintSourceSpec, ...]:
        return tuple(sorted(self._specs.values(), key=lambda item: item.bit))

    def sink_policies(self) -> tuple[tuple[str, tuple[str, ...]], ...]:
        return tuple(
            (name, tuple(sorted(labels)))
            for name, labels in sorted(self._policies.items())
        )

    def report(self) -> TaintReport:
        """Return the registered sources, allowed checks and blocked sinks."""
        return TaintReport(
            sources=self.source_specs(),
            checks=tuple(self._checks),
            blocked=tuple(self._blocked),
            budget=self._budget,
        )

    def _check_budget(self, bits: int, loc: SourceLocation) -> None:
        count = bits.bit_count()
        if count > self._budget:
            _fail(
                "E008",
                "taint budget exceeded",
                reason=f"taint carries {count} bits, budget is {self._budget}",
                help_text="raise the taint budget or split the analysis",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )

    def combine_bits(
        self,
        *taints: int,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> int:
        """OR several taint bit masks into one mask."""
        loc = self.location.resolve(span=span, line=line, col=col)
        if not taints:
            _fail(
                "E003",
                "combine_bits needs at least one taint",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        bits = 0
        for index, item in enumerate(taints):
            bits |= _require_int(item, f"taints[{index}]", loc, minimum=0, code="E008")
        return bits

    def split_bits(
        self,
        bits: int,
        *,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> tuple[int, ...]:
        """Split a taint mask into its single-bit values, lowest first."""
        loc = self.location.resolve(span=span, line=line, col=col)
        value = _require_int(bits, "bits", loc, minimum=0, code="E008")
        return tuple(
            1 << index for index in range(value.bit_length()) if value & (1 << index)
        )

    def declassify(
        self,
        value: Any,
        label: str,
        *,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> TaintedValue:
        """Remove one registered source label from a value's taint."""
        loc = self.location.resolve(span=span, line=line, col=col)
        name = _require_str(label, "label", loc, identifier=True)
        bit = self._labels.get(name)
        if bit is None:
            _fail(
                "E008",
                f"unknown taint label {name!r}",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        bits = self.taint_of(value, span=loc.span, line=loc.line, col=loc.col)
        prior = value.origins if isinstance(value, TaintedValue) else ()
        raw = value.value if isinstance(value, TaintedValue) else value
        return TaintedValue(
            value=raw,
            taint=bits & ~bit,
            origins=tuple(origin for origin in prior if origin != name),
        )

    def from_env(
        self,
        name: str,
        *,
        environ: Mapping[str, str] | None = None,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> TaintedValue:
        """Read one environment variable and mark it with the ``env`` label."""
        loc = self.location.resolve(span=span, line=line, col=col)
        key = _require_str(name, "name", loc)
        source = (
            os.environ if environ is None else _require_mapping(environ, "environ", loc)
        )
        if key not in source:
            _fail(
                "E001",
                f"environment variable {key!r} is not set",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        value = _require_str(source[key], f"environ[{key!r}]", loc, nonempty=False)
        self._auto_source(
            "env", kind="env", risk="medium", description="Environment variable input"
        )
        return self.source("env", value, span=loc.span, line=loc.line, col=loc.col)

    def from_argv(
        self,
        index: int = 1,
        *,
        argv: Iterable[str] | None = None,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> TaintedValue:
        """Read one process argument and mark it with the ``argv`` label."""
        loc = self.location.resolve(span=span, line=line, col=col)
        position = _require_int(index, "index", loc, minimum=0)
        tokens = _require_iterable(sys.argv if argv is None else argv, "argv", loc)
        if position >= len(tokens):
            _fail(
                "E001",
                f"argv index {position} is out of range",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        for item_index, item in enumerate(tokens):
            _require_str(item, f"argv[{item_index}]", loc, nonempty=False)
        self._auto_source(
            "argv", kind="argv", risk="high", description="Process argument input"
        )
        return self.source(
            "argv", tokens[position], span=loc.span, line=loc.line, col=loc.col
        )

    def from_file(
        self,
        path: str | os.PathLike[str],
        *,
        encoding: str = "utf-8",
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> TaintedValue:
        """Read a text file and mark its contents with the ``file`` label."""
        loc = self.location.resolve(span=span, line=line, col=col)
        if not isinstance(path, (str, os.PathLike)):
            _fail(
                "E003",
                "path must be a str or path-like object",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        codec = _require_str(encoding, "encoding", loc)
        try:
            value = Path(path).read_text(encoding=codec)
        except (OSError, UnicodeError) as error:
            _fail(
                "E001",
                "cannot read tainted file",
                reason=f"{type(error).__name__}: {error}",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        self._auto_source("file", kind="file", risk="high", description="File contents")
        return self.source("file", value, span=loc.span, line=loc.line, col=loc.col)

    def from_http(
        self,
        body: str | bytes,
        *,
        headers: Mapping[str, str] | None = None,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> TaintedValue:
        """Mark an HTTP body and optional headers with the ``http`` label."""
        loc = self.location.resolve(span=span, line=line, col=col)
        if type(body) is not str and not isinstance(body, (bytes, bytearray)):
            _fail(
                "E003",
                "body must be a str or bytes",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        header_map: dict[str, str] = {}
        if headers is not None:
            mapping = _require_mapping(headers, "headers", loc)
            for key, item in mapping.items():
                header_name = _require_str(key, "header name", loc)
                header_map[header_name] = _require_str(
                    item, f"headers[{header_name!r}]", loc, nonempty=False
                )
        self._auto_source(
            "http", kind="http", risk="high", description="HTTP request input"
        )
        return self.source(
            "http",
            {"body": body, "headers": header_map},
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )

    def from_llm(
        self,
        text: str,
        *,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> TaintedValue:
        """Mark model output with the ``llm`` label (prompt injection risk)."""
        loc = self.location.resolve(span=span, line=line, col=col)
        value = _require_str(text, "text", loc, nonempty=False)
        self._auto_source(
            "llm", kind="llm", risk="critical", description="Model output"
        )
        return self.source("llm", value, span=loc.span, line=loc.line, col=loc.col)

    def from_browser(
        self,
        text: str,
        *,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> TaintedValue:
        """Mark page or DOM text with the ``browser`` label."""
        loc = self.location.resolve(span=span, line=line, col=col)
        value = _require_str(text, "text", loc, nonempty=False)
        self._auto_source(
            "browser", kind="browser", risk="high", description="Browser DOM text"
        )
        return self.source("browser", value, span=loc.span, line=loc.line, col=loc.col)

    def _allowed_labels(self, name: str) -> frozenset[str]:
        if name in DYNAMIC_CODE_SINKS:
            return frozenset()
        return self._policies.get(name, frozenset())

    def taint_of(
        self,
        value: Any,
        *,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> int:
        loc = self.location.resolve(span=span, line=line, col=col)
        return _taint_bits(value, loc)

    def labels_for(
        self,
        taint: int,
        *,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> tuple[str, ...]:
        loc = self.location.resolve(span=span, line=line, col=col)
        bits = _require_int(taint, "taint", loc, minimum=0, code="E008")
        labels: list[str] = []
        remaining = bits
        for name, bit in self.sources:
            if bits & bit:
                labels.append(name)
            remaining &= ~bit
        bit = 1
        while remaining:
            if remaining & bit:
                labels.append(f"bit:{bit.bit_length() - 1}")
            remaining &= ~bit
            bit <<= 1
        return tuple(labels)

    def trace(
        self,
        value: Any,
        *,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> tuple[str, ...]:
        """Return the source labels recorded on a tainted value's path."""
        loc = self.location.resolve(span=span, line=line, col=col)
        if isinstance(value, TaintedValue) and value.origins:
            return value.origins
        bits = self.taint_of(value, span=loc.span, line=loc.line, col=loc.col)
        if not bits:
            return ()
        return self.labels_for(bits, span=loc.span, line=loc.line, col=loc.col)

    def source(
        self,
        label: str,
        value: Any,
        *,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> TaintedValue:
        loc = self.location.resolve(span=span, line=line, col=col)
        name = _require_str(label, "label", loc, identifier=True)
        if name not in self._labels:
            self._auto_source(name, kind="generic", risk="high", description="")
        bits = self.taint_of(value, span=loc.span, line=loc.line, col=loc.col)
        bits |= self._labels[name]
        self._check_budget(bits, loc)
        prior = value.origins if isinstance(value, TaintedValue) else ()
        return TaintedValue(
            value=value,
            taint=bits,
            origins=_merge_origins(prior, (name,)),
        )

    def combine(
        self,
        op: str,
        *values: Any,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> TaintedValue:
        """Apply an operator and OR every operand's taint into the result."""
        loc = self.location.resolve(span=span, line=line, col=col)
        name = _require_str(op, "op", loc)
        entry = _OPERATORS.get(name)
        if entry is None:
            _fail(
                "E003",
                f"unknown taint operator {name!r}",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        function, arity = entry
        if arity and len(values) != arity:
            _fail(
                "E003",
                f"operator {name!r} needs {arity} operands",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        if not arity and not values:
            _fail(
                "E003",
                f"operator {name!r} needs at least one operand",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        bits = 0
        raw: list[Any] = []
        for value in values:
            bits |= self.taint_of(value, span=loc.span, line=loc.line, col=loc.col)
            raw.append(value.value if isinstance(value, TaintedValue) else value)
        self._check_budget(bits, loc)
        origins = _merge_origins(
            *(
                value.origins if isinstance(value, TaintedValue) else ()
                for value in values
            )
        )
        try:
            result = function(*raw)
        except Exception as error:
            _fail(
                "E001",
                f"taint operator {name!r} failed",
                reason=f"{type(error).__name__}: {error}",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        return TaintedValue(value=result, taint=bits, origins=origins)

    def project(
        self,
        container: Any,
        key: Any,
        *,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> TaintedValue:
        """Project an index/key while preserving container and index taint."""
        loc = self.location.resolve(span=span, line=line, col=col)
        bits = self.taint_of(container, span=loc.span, line=loc.line, col=loc.col)
        bits |= self.taint_of(key, span=loc.span, line=loc.line, col=loc.col)
        self._check_budget(bits, loc)
        base = container.value if isinstance(container, TaintedValue) else container
        index = key.value if isinstance(key, TaintedValue) else key
        try:
            result = base[index]
        except Exception as error:
            _fail(
                "E001",
                "taint projection failed",
                reason=f"{type(error).__name__}: {error}",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        origins = _merge_origins(
            container.origins if isinstance(container, TaintedValue) else (),
            key.origins if isinstance(key, TaintedValue) else (),
        )
        return TaintedValue(value=result, taint=bits, origins=origins)

    def _sink_name(self, sink: Any, loc: SourceLocation) -> str:
        if isinstance(sink, str):
            name = _require_str(sink, "sink", loc).lower()
        elif callable(sink):
            name = getattr(sink, "__name__", "")
            if (
                sink not in (builtins.exec, builtins.eval, builtins.compile)
                and name not in DYNAMIC_CODE_SINKS
            ):
                _fail(
                    "E003",
                    "callable sinks must be a dynamic-code builtin",
                    span=loc.span,
                    line=loc.line,
                    col=loc.col,
                )
            name = name.lower()
        else:
            _fail(
                "E003",
                "sink must be a name or dynamic-code builtin",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        if name not in DYNAMIC_CODE_SINKS and name not in POLICY_SINKS:
            _fail(
                "E003",
                f"sink {name!r} is not a known sink",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        return name

    def enforce_sink(
        self,
        sink: Any,
        value: Any,
        *,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> TaintSinkCheck:
        """Block tainted input to exec/eval/compile; never execute the sink."""
        return self.enforce_sinks((sink,), value, span=span, line=line, col=col)[0]

    def enforce_sinks(
        self,
        sinks: Iterable[Any],
        value: Any,
        *,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> tuple[TaintSinkCheck, ...]:
        """Check one value against several sinks at once.

        Every sink name is validated before the value is inspected.  Dynamic
        code sinks reject every tainted label.  Policy sinks (path, url, sql,
        shell, html, json, js, regex, log, module, ffi, deserialize, exception,
        panic, debug, fuzz, tool) reject taint by default; a sink policy can
        allow named labels for that sink only.  If any sink is blocked, the
        batch fails with ``E008`` and no check is returned; otherwise one
        allowed check is returned per sink.
        """
        loc = self.location.resolve(span=span, line=line, col=col)
        names = tuple(
            self._sink_name(sink, loc)
            for sink in _require_iterable(sinks, "sinks", loc)
        )
        bits = self.taint_of(value, span=loc.span, line=loc.line, col=loc.col)
        labels = (
            self.labels_for(bits, span=loc.span, line=loc.line, col=loc.col)
            if bits
            else ()
        )
        checks: list[TaintSinkCheck] = []
        blocked: list[tuple[str, tuple[str, ...]]] = []
        for name in names:
            if set(labels) <= self._allowed_labels(name):
                check = TaintSinkCheck(sink=name, labels=labels)
                checks.append(check)
                self._checks.append(check)
            else:
                blocked.append((name, labels))
        if blocked:
            self._blocked.extend(blocked)
            name, labels = blocked[0]
            if name in DYNAMIC_CODE_SINKS:
                help_text = "do not pass tainted data to a dynamic-code sink"
                note = "dynamic code sink boundary"
            else:
                help_text = (
                    "sanitize the value or declassify the listed labels "
                    f"before the {name} sink"
                )
                note = "taint sink boundary"
            _fail(
                "E008",
                f"{name} sink received tainted input",
                reason=f"taint bits {bits:#x} originate from {list(labels)}",
                help_text=help_text,
                note=note,
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        return tuple(checks)


def sandbox_taint_flow_enforce(
    sources: Mapping[str, int] | None = None,
    *,
    policies: Mapping[str, Iterable[str]] | None = None,
    budget: int = DEFAULT_TAINT_BUDGET,
    span: tuple[int, int] | None = None,
    line: int = 0,
    col: int = 0,
) -> TaintEngine:
    """Create a taint engine with optional sources, sink policies and budget."""
    loc = _location(span, line, col)
    return TaintEngine(labels=sources, location=loc, policies=policies, budget=budget)


# ---------------------------------------------------------------------------
# 79. Best-effort secret zeroization (real wrapper, explicit caveat)
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ZeroizationReceipt:
    secret_type: str
    length: int
    zeroized: bool
    zeroized_bytes: int
    caveat: str
    reason: str


class SecretDrop:
    """Wrapper that zeroes supported mutable buffers on ``drop()``."""

    def __init__(
        self,
        secret: Any,
        location: SourceLocation,
        *,
        require_mutable: bool = False,
    ) -> None:
        self.secret = secret
        self.location = location
        self._receipt: ZeroizationReceipt | None = None
        self._kind, self.zeroizable, self._length, self._reason = _classify_secret(
            secret, location
        )
        if require_mutable and not self.zeroizable:
            _fail(
                "E003",
                "secret cannot be zeroized by this Python wrapper",
                reason=self._reason,
                help_text="pass a mutable bytearray, memoryview, array, or list of ints",
                span=location.span,
                line=location.line,
                col=location.col,
            )

    @property
    def reason(self) -> str:
        return self._reason

    @property
    def kind(self) -> str:
        return self._kind

    @property
    def length(self) -> int:
        return self._length

    @property
    def receipt(self) -> ZeroizationReceipt | None:
        return self._receipt

    def is_dropped(self) -> bool:
        return self._receipt is not None

    def __str__(self) -> str:
        return "<redacted>"

    def __repr__(self) -> str:
        return (
            f"SecretDrop(kind={self._kind!r}, length={self._length}, "
            f"dropped={self.is_dropped()})"
        )

    def __format__(self, format_spec: str) -> str:
        return "<redacted>"

    def drop(
        self,
        *,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> ZeroizationReceipt:
        if self._receipt is not None:
            return self._receipt
        loc = self.location.resolve(span=span, line=line, col=col)
        zeroized_bytes = 0
        if self.zeroizable:
            try:
                zeroized_bytes = self._zeroize(loc)
            except PillarError:
                raise
            except Exception as error:
                _fail(
                    "E007",
                    "secret zeroization failed",
                    reason=f"{type(error).__name__}: {error}",
                    help_text="use a mutable contiguous buffer supported by this wrapper",
                    span=loc.span,
                    line=loc.line,
                    col=loc.col,
                )
        self._receipt = ZeroizationReceipt(
            secret_type=self._kind,
            length=self._length,
            zeroized=self.zeroizable,
            zeroized_bytes=zeroized_bytes,
            caveat=ZEROIZATION_CAVEAT,
            reason=self._reason,
        )
        return self._receipt

    def _zeroize(self, loc: SourceLocation) -> int:
        secret = self.secret
        if self._kind == "bytearray":
            secret[:] = bytes(self._length)
            return self._length
        if self._kind == "memoryview":
            target = secret if secret.format == "B" else secret.cast("B")
            target[:] = bytes(target.nbytes)
            return target.nbytes
        if self._kind in {"list", "array"}:
            for index in range(self._length):
                secret[index] = 0
            return self._length
        _fail(
            "E007",
            "secret kind is not zeroizable",
            span=loc.span,
            line=loc.line,
            col=loc.col,
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> bool:
        self.drop()
        return False


def _classify_secret(secret: Any, loc: SourceLocation) -> tuple[str, bool, int, str]:
    try:
        length = len(secret)
    except TypeError:
        length = 0
    length = _require_int(length, "secret length", loc, minimum=0, code="E008")
    if isinstance(secret, bytearray):
        return (
            "bytearray",
            True,
            length,
            "mutable bytearray can be overwritten in place",
        )
    if isinstance(secret, array.array):
        if secret.typecode in "bBhHiIlLqQ":
            return "array", True, length, "integer array can be overwritten in place"
        return (
            "array",
            False,
            length,
            "non-integer array is not a byte secret",
        )
    if isinstance(secret, memoryview):
        if not secret.readonly:
            return "memoryview", True, length, "writable memoryview can be overwritten"
        return "memoryview", False, length, "read-only memoryview cannot be overwritten"
    if isinstance(secret, list):
        # Only integer slots can be overwritten with `0`. A list of strings or
        # bytes would keep its element buffers alive: rewriting the slot to an
        # integer corrupts the list without wiping anything.
        integers = all(
            isinstance(item, int) and not isinstance(item, bool) for item in secret
        )
        if integers:
            return "list", True, length, "mutable integer list slots can be overwritten"
        return (
            "list",
            False,
            length,
            "list elements are not integers; their buffers cannot be wiped in place",
        )
    kind = type(secret).__name__
    return (
        kind,
        False,
        length,
        f"{kind} is immutable to this wrapper and cannot be wiped in place",
    )


def sandbox_zeroize_secret_drop(
    secret: Any,
    *,
    require_mutable: bool = False,
    span: tuple[int, int] | None = None,
    line: int = 0,
    col: int = 0,
) -> SecretDrop:
    """Wrap ``secret`` for best-effort in-place zeroization.

    The wrapper never claims cryptographic erasure: ``ZEROIZATION_CAVEAT`` is
    attached to every receipt.  Immutable Python values are reported, not
    silently declared wiped.
    """
    loc = _location(span, line, col)
    _require_bool(require_mutable, "require_mutable", loc)
    return SecretDrop(secret, loc, require_mutable=require_mutable)


# ---------------------------------------------------------------------------
# 80. Violation journal and recovery simulation
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ViolationRecord:
    index: int
    kind: str
    message: str
    location: SourceLocation
    strategy: str
    recovered: bool = False
    recovery_note: str = ""


class ViolationJournal:
    """Deterministic journal of sandbox violations and simulated recoveries."""

    def __init__(self, location: SourceLocation | None = None) -> None:
        self.location = location or SourceLocation()
        self._records: list[ViolationRecord] = []

    def record(
        self,
        kind: str,
        message: str,
        *,
        strategy: str = "fallback",
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> ViolationRecord:
        loc = self.location.resolve(span=span, line=line, col=col)
        name = _require_str(kind, "kind", loc, identifier=True)
        text = _require_str(message, "message", loc)
        choice = _require_str(strategy, "strategy", loc)
        if choice not in _RECOVERY_STRATEGIES:
            _fail(
                "E003",
                f"strategy must be one of {sorted(_RECOVERY_STRATEGIES)}",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        entry = ViolationRecord(
            index=len(self._records),
            kind=name,
            message=text,
            location=loc,
            strategy=choice,
        )
        self._records.append(entry)
        return entry

    def recover(
        self,
        index: int,
        *,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> ViolationRecord:
        loc = self.location.resolve(span=span, line=line, col=col)
        position = _require_int(index, "index", loc, minimum=0)
        if position >= len(self._records):
            _fail(
                "E006",
                f"violation record {position} does not exist",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        entry = self._records[position]
        if entry.recovered:
            _fail(
                "E003",
                f"violation record {position} was already recovered",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        updated = ViolationRecord(
            index=entry.index,
            kind=entry.kind,
            message=entry.message,
            location=entry.location,
            strategy=entry.strategy,
            recovered=True,
            recovery_note=f"simulated {entry.strategy} recovery; no signal handler installed",
        )
        self._records[position] = updated
        return updated

    def snapshot(self) -> tuple[ViolationRecord, ...]:
        return tuple(self._records)

    def pending(self) -> tuple[ViolationRecord, ...]:
        return tuple(entry for entry in self._records if not entry.recovered)

    def summary(self) -> str:
        pending = sum(1 for entry in self._records if not entry.recovered)
        return f"ViolationJournal({len(self._records)} records, {pending} pending)"

    def export(self) -> list[dict[str, Any]]:
        """Return JSON-serializable record dictionaries in journal order."""
        return [asdict(entry) for entry in self._records]

    def install_signal_handlers(
        self,
        *,
        span: tuple[int, int] | None = None,
        line: int | None = None,
        col: int | None = None,
    ) -> NoReturn:
        loc = self.location.resolve(span=span, line=line, col=col)
        _reject_hardware(
            "signal trapping",
            loc,
            detail="no SIGSEGV/SIGILL handler is installed by this Python module",
        )

    def execute(self) -> NoReturn:
        self.install_signal_handlers()


def sandbox_violation_trap_recover(
    violations: Iterable[Any] = (),
    *,
    span: tuple[int, int] | None = None,
    line: int = 0,
    col: int = 0,
    execute: bool = False,
) -> ViolationJournal:
    """Create a violation journal and optionally seed it with records.

    Signal trapping is not available here.  ``execute=True`` or
    ``journal.install_signal_handlers()`` reports ``E007``; recording and
    recovery simulation remain real, deterministic operations.
    """
    loc = _location(span, line, col)
    _require_bool(execute, "execute", loc)
    journal = ViolationJournal(loc)
    for index, item in enumerate(_require_iterable(violations, "violations", loc)):
        label = f"violations[{index}]"
        if isinstance(item, Mapping):
            kind = item.get("kind")
            message = item.get("message")
            strategy = item.get("strategy", "fallback")
        elif isinstance(item, (tuple, list)) and 2 <= len(item) <= 3:
            kind, message = item[0], item[1]
            strategy = item[2] if len(item) == 3 else "fallback"
        else:
            _fail(
                "E003",
                f"{label} must be a mapping or (kind, message, strategy) tuple",
                span=loc.span,
                line=loc.line,
                col=loc.col,
            )
        journal.record(kind, message, strategy=strategy)
    if execute:
        journal.install_signal_handlers()
    return journal


__all__ = [
    "DEFAULT_TAINT_BUDGET",
    "DYNAMIC_CODE_SINKS",
    "POLICY_SINKS",
    "REFERENCE_CAVEAT",
    "TAINT_RISKS",
    "TAINT_SOURCE_KINDS",
    "ZEROIZATION_CAVEAT",
    "BarrierAnnotation",
    "BoundsVerification",
    "CapabilityEpoch",
    "CfiShadowStackPlan",
    "CfiTargetSpec",
    "FuelMeter",
    "FuelSnapshot",
    "HeapRegionSpec",
    "MprotectIsolationPlan",
    "MprotectRegion",
    "PkuDomainPlan",
    "PkuDomainSpec",
    "PkuDomainToken",
    "PkuTransition",
    "SandboxPlan",
    "SecretDrop",
    "ShadowStackSlot",
    "SourceLocation",
    "SpectreBarrierPlan",
    "SpectreSite",
    "SyscallAllowlistPlan",
    "SyscallRule",
    "TaggedCapability",
    "TaintEngine",
    "TaintReport",
    "TaintSinkCheck",
    "TaintSourceSpec",
    "TaintedValue",
    "ViolationJournal",
    "ViolationRecord",
    "ZeroizationReceipt",
    "sandbox_cfi_shadow_stack_emit",
    "sandbox_deterministic_fuel_meter",
    "sandbox_ebpf_syscall_synthesize",
    "sandbox_fat_pointer_bounds_verify",
    "sandbox_mprotect_heap_isolate",
    "sandbox_pku_mpk_domain_switch",
    "sandbox_spectre_lfence_inject",
    "sandbox_taint_flow_enforce",
    "sandbox_violation_trap_recover",
    "sandbox_zeroize_secret_drop",
]
