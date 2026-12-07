"""`polyglot test --generate`: boundary-value cases from a function signature.

There is no oracle. A `.poly` file says what a function takes and returns; it
does not say what it should return, so this generator cannot check correctness
and does not claim to. What it can check without guessing:

- the call terminates and does not raise (looping and recursive functions are
  skipped rather than given a wall-clock timeout, because a skip is honest
  and a hang is not);
- the value it returns has the declared return type;
- the default-argument call returns the same thing twice, which catches
  uninitialised state and hidden randomness.

The inputs are boundary values per type — zero, one, minus one, the extremes
of the integer width, the empty and one-character string — crossed by varying
one parameter at a time. That is a probe, not a proof, and the output says so.
"""

from __future__ import annotations

from dataclasses import dataclass

from api.ast_walk import iter_nodes
from backends.move_check import render_type
from compiler.core.ast_nodes import Call, FnDecl, For, Ident, Loop, While, WhileLet

BOUNDARIES: dict[str, list[object]] = {
    "i64": [0, 1, -1, 2, -2, 7, 2**63 - 1, -(2**63)],
    "u64": [0, 1, 2**64 - 1],
    "u32": [0, 1, 2**32 - 1],
    "usize": [0, 1, 2, 2**64 - 1],
    "isize": [0, 1, -1, 2**63 - 1, -(2**63)],
    "i32": [0, 1, -1, 2**31 - 1, -(2**31)],
    "f64": [0.0, 1.0, -1.0, 1e308, -1e308],
    "bool": [False, True],
    "String": ["", "a", "abc"],
    "char": ["a", "\u00e9"],
}

DEFAULTS: dict[str, object] = {
    "i64": 0,
    "u64": 0,
    "u32": 0,
    "usize": 0,
    "isize": 0,
    "i32": 0,
    "f64": 0.0,
    "bool": False,
    "String": "",
    "char": "a",
}

MAX_CASES_PER_FUNCTION = 24
LOOPING = (Loop, While, WhileLet, For)


@dataclass(frozen=True)
class Case:
    function: str
    args: tuple[object, ...]
    label: str


@dataclass(frozen=True)
class Outcome:
    case: Case
    status: str  # passed | failed | skipped
    detail: str = ""
    value: object = None


@dataclass
class Report:
    outcomes: list[Outcome]
    considered: list[str]
    skipped: dict[str, str]

    @property
    def passed(self) -> int:
        return sum(1 for outcome in self.outcomes if outcome.status == "passed")

    @property
    def failed(self) -> int:
        return sum(1 for outcome in self.outcomes if outcome.status == "failed")


def parameter_types(fn: FnDecl) -> list[str] | None:
    types = [render_type(param.ty) for param in fn.params]
    if any(ty is None or ty not in BOUNDARIES for ty in types):
        return None
    return [ty for ty in types if ty is not None]


def skip_reason(fn: FnDecl, *, run_looping: bool = False) -> str | None:
    """Why this function cannot be probed, or None when it can.

    ``run_looping`` is true when the caller has a worker it can kill, so a loop
    that does not terminate costs one deadline instead of the whole run. Without
    a worker the skip is the honest answer, because the runner is in-process and
    cannot interrupt itself.
    """
    if fn.generics:
        return "generic parameters have no concrete type to probe"
    types = parameter_types(fn)
    if types is None:
        return "a parameter type is outside the boundary table"
    body = fn.body
    if body is None:
        return "no body"
    nodes = list(iter_nodes(body))
    if not run_looping and any(isinstance(node, LOOPING) for node in nodes):
        return "contains a loop; a boundary case could not be bounded"
    if not run_looping and any(
        isinstance(node, Call)
        and isinstance(node.func, Ident)
        and node.func.name == fn.name
        for node in nodes
    ):
        return "recursive; a boundary case could not be bounded"
    return None


def cases_for(fn: FnDecl) -> list[Case]:
    """One parameter varied at a time over its boundary values, others default."""
    types = parameter_types(fn)
    if types is None:
        return []
    cases: list[Case] = [Case(fn.name, tuple(DEFAULTS[ty] for ty in types), "defaults")]
    seen = {cases[0].args}
    for index, ty in enumerate(types):
        for value in BOUNDARIES[ty]:
            args = [DEFAULTS[other] for other in types]
            args[index] = value
            if tuple(args) in seen:
                continue
            seen.add(tuple(args))
            label = f"param {index + 1} = {value!r}"
            cases.append(Case(fn.name, tuple(args), label))
            if len(cases) >= MAX_CASES_PER_FUNCTION:
                return cases
    return cases


def _type_matches(value: object, declared: str | None) -> bool:
    if declared in (None, "()"):
        return value is None
    if declared == "i64":
        return isinstance(value, int) and not isinstance(value, bool)
    if declared in ("u64", "u32", "usize", "isize", "i32"):
        return isinstance(value, int) and not isinstance(value, bool)
    if declared == "f64":
        return isinstance(value, float)
    if declared == "bool":
        return isinstance(value, bool)
    if declared == "String":
        return isinstance(value, str)
    if declared == "char":
        return isinstance(value, str) and len(value) == 1
    return True


def run_cases(
    namespace: dict,
    cases: list[Case],
    declared: dict[str, str | None],
    repeat_default: bool = True,
    fail_fast: bool = False,
) -> list[Outcome]:
    outcomes: list[Outcome] = []
    for case in cases:
        callable_fn = namespace.get(case.function)
        if not callable(callable_fn):
            outcomes.append(Outcome(case, "failed", "missing from the compiled module"))
            if fail_fast:
                break
            continue
        try:
            value = callable_fn(*case.args)
            again = (
                callable_fn(*case.args)
                if repeat_default and case.label == "defaults"
                else value
            )
        except Exception as error:
            outcomes.append(
                Outcome(case, "failed", f"raised {type(error).__name__}: {error}")
            )
            if fail_fast:
                break
            continue
        if again != value:
            outcomes.append(
                Outcome(
                    case,
                    "failed",
                    f"repeat call returned {again!r}, first call {value!r}",
                )
            )
            if fail_fast:
                break
            continue
        declared_type = declared.get(case.function)
        if not _type_matches(value, declared_type):
            outcomes.append(
                Outcome(
                    case,
                    "failed",
                    f"returned {type(value).__name__} {value!r}, declared {declared_type}",
                )
            )
            if fail_fast:
                break
            continue
        outcomes.append(Outcome(case, "passed", value=value))
    return outcomes


@dataclass
class Plan:
    """The cases a run would execute, separated from the execution itself.

    A worker needs the plan before it can take its shard, and building it must
    not run anything: the whole point of the worker is that a case which never
    returns is killed, so a shard cannot be discovered by running.
    """

    cases: list[Case]
    considered: list[str]
    skipped: dict[str, str]
    declared: dict[str, str | None]


def plan(
    program,
    name_filter: str | None = None,
    run_looping: bool = False,
) -> Plan:
    considered: list[str] = []
    skipped: dict[str, str] = {}
    cases: list[Case] = []
    declared: dict[str, str | None] = {}

    for item in program.items:
        if not isinstance(item, FnDecl) or item.name.startswith("_"):
            continue
        if item.attributes and any(attr.name == "test" for attr in item.attributes):
            continue
        if name_filter is not None and name_filter not in item.name:
            skipped[item.name] = f"filtered out by --filter {name_filter}"
            continue
        reason = skip_reason(item, run_looping=run_looping)
        if reason is not None:
            skipped[item.name] = reason
            continue
        considered.append(item.name)
        declared[item.name] = render_type(item.ret) if item.ret is not None else "()"
        cases.extend(cases_for(item))
    return Plan(cases, considered, skipped, declared)


def generate(
    program,
    namespace: dict,
    fail_fast: bool = False,
    name_filter: str | None = None,
    run_looping: bool = False,
) -> Report:
    planned = plan(program, name_filter=name_filter, run_looping=run_looping)
    outcomes = run_cases(
        namespace, planned.cases, planned.declared, fail_fast=fail_fast
    )
    return Report(outcomes, planned.considered, planned.skipped)


def _encode_value(value: object) -> object:
    """A boundary value as JSON, keeping the exact repr for anything exotic."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    return {"__repr__": repr(value)}


class _Repr:
    """A stand-in that renders exactly as the value it was encoded from."""

    def __init__(self, text: str) -> None:
        self._text = text

    def __repr__(self) -> str:
        return self._text

    def __eq__(self, other: object) -> bool:
        return isinstance(other, _Repr) and other._text == self._text

    def __hash__(self) -> int:
        return hash(self._text)


def _decode_value(value: object) -> object:
    if isinstance(value, dict) and set(value) == {"__repr__"}:
        return _Repr(str(value["__repr__"]))
    return value


def to_payload(report: Report) -> dict:
    """The report as JSON-safe data, for a worker handing results back."""
    return {
        "outcomes": [
            {
                "function": outcome.case.function,
                "args": [_encode_value(arg) for arg in outcome.case.args],
                "label": outcome.case.label,
                "status": outcome.status,
                "detail": outcome.detail,
                "value": _encode_value(outcome.value),
            }
            for outcome in report.outcomes
        ],
        "considered": list(report.considered),
        "skipped": dict(report.skipped),
    }


def from_payload(payload: dict) -> Report:
    outcomes = [
        Outcome(
            Case(
                str(row["function"]),
                tuple(_decode_value(arg) for arg in row["args"]),
                str(row["label"]),
            ),
            str(row["status"]),
            str(row.get("detail", "")),
            _decode_value(row.get("value")),
        )
        for row in payload.get("outcomes", [])
    ]
    return Report(
        outcomes,
        [str(name) for name in payload.get("considered", [])],
        {str(name): str(reason) for name, reason in payload.get("skipped", {}).items()},
    )


def render(report: Report) -> list[str]:
    total = len(report.outcomes)
    lines = [
        f"generated {total} case(s) for {len(report.considered)} function(s); "
        f"{report.passed} passed, {report.failed} failed",
    ]
    failed = [outcome for outcome in report.outcomes if outcome.status == "failed"]
    for outcome in failed:
        lines.append(
            f"  FAIL {outcome.case.function}({', '.join(repr(a) for a in outcome.case.args)}) "
            f"[{outcome.case.label}]: {outcome.detail}"
        )
    for name, reason in sorted(report.skipped.items()):
        lines.append(f"  skipped `{name}`: {reason}")
    lines += [
        "",
        "these cases check termination, the declared return type, and that a default call",
        "repeats; they do not check correctness, because the file contains no oracle. Boundary",
        "values vary one parameter at a time and stop at the per-function cap.",
    ]
    return lines
