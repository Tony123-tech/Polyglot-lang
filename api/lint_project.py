"""Project-wide lint for `polyglot lint --cross-file` (item 58).

Single-file lint asks "is this function called in this file". Across a project
the same question has a different answer, so uncalled functions are decided
from the union of calls over every `.poly` file under the root. Unused bindings
and inline hints stay per file; a binding is not visible outside its function.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from api.callgraph import build, functions
from api.lint import (  # pylint: disable=redefined-builtin  # project warning type, not builtin Warning
    Warning,
    inline_hints,
    unused_bindings,
)
from compiler.core.lexer import lex
from compiler.core.parser import parse


@dataclass(frozen=True)
class Entry:
    path: Path
    warning: Warning


@dataclass(frozen=True)
class ProjectReport:
    entries: list[Entry]
    files: int
    unreadable: list[tuple[Path, str]]


EXEMPT_PREFIX = ("_",)
EXEMPT_FLAGS = ("main",)


def _uncalled(name: str, fn, calls: set[str]) -> bool:
    if name in EXEMPT_FLAGS or name.startswith(EXEMPT_PREFIX):
        return False
    if getattr(fn, "is_pub", False):
        return False
    if any(attr.name == "no_mangle" for attr in fn.attributes):
        return False
    if any(attr.name == "test" for attr in fn.attributes):
        return False
    return name not in calls


def scan(root: Path) -> ProjectReport:
    files = sorted(root.rglob("*.poly")) if root.is_dir() else [root]
    entries: list[Entry] = []
    unreadable: list[tuple[Path, str]] = []
    programs: list[tuple[Path, object]] = []
    calls: set[str] = set()
    for path in files:
        try:
            program = parse(lex(path.read_text(encoding="utf-8")))
        except Exception as error:
            unreadable.append((path, str(error).splitlines()[0]))
            continue
        programs.append((path, program))
        calls.update(edge.callee for edge in build(program).edges)
    for path, program in programs:
        for warning in unused_bindings(program):
            entries.append(Entry(path, warning))
        for warning in inline_hints(program):
            entries.append(Entry(path, warning))
        for fn in functions(program):
            if _uncalled(fn.name, fn, calls):
                entries.append(
                    Entry(
                        path,
                        Warning(
                            "dead-code",
                            f"function `{fn.name}` is not called from any file under {root}",
                            fn.line,
                            fn.col,
                        ),
                    )
                )
    return ProjectReport(entries, len(programs), unreadable)


def render(report: ProjectReport) -> list[str]:
    lines = [f"lint: {len(report.entries)} warning(s) across {report.files} file(s)"]
    for entry in report.entries:
        lines.append(
            f"{entry.path}:{entry.warning.line}:{entry.warning.col}: "
            f"warning: {entry.warning.message} [{entry.warning.kind}]"
        )
    for path, reason in report.unreadable:
        lines.append(f"{path}: skipped, does not parse: {reason}")
    return lines
