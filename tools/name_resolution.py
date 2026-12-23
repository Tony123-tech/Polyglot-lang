"""Report identifiers that resolve to nothing, with the scope that should have held them.

The compiler's own identifier check reads a program-wide set of names, so a name
declared in one function answers a use in another and the mistake survives to
run time. `compiler/analysis/scope.py` gives the scope-aware answer; this tool
puts it on the command line so the answer can be read over a tree of programs
without changing what `polyglot check` does.

    python -m tools.name_resolution examples
    python -m tools.name_resolution --check examples stdlib

The host vocabulary is part of the answer: `split(x, ",")` is the free-function
spelling of a method, and `write_text` arrives through `include!("std:fs")`, so
both resolve through the same tables the translator consults. `--no-host`
turns that off and reports the strict answer, which is what a program with no
Python lane in front of it would see.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

from compiler.analysis.scope import Unresolved, unresolved
from compiler.core.include_expander import IncludeError, expand_includes
from compiler.core.lexer import Lexer
from compiler.core.parser import Parser


def host_names() -> set[str]:
    """The names the Python lane answers that no `.poly` file declares."""
    from backends.python import translator

    names = set(translator._runtime_namespace())
    names |= set(translator.Translator._METHOD_HANDLER_NAMES)
    names |= set(translator._METHOD_REWRITES)
    return names


def _program(path: Path):
    source = path.read_text(encoding="utf-8")
    program = Parser(Lexer(source).lex()).parse_program()
    return expand_includes(program, path)


def scan(path: Path, allow: set[str]) -> tuple[list[Unresolved], str | None]:
    """`(findings, why this file could not be read)` for one program."""
    try:
        program = _program(path)
    except IncludeError as error:
        return [], f"include: {error}"
    except Exception as error:  # a syntax error is not a name error
        return [], f"{type(error).__name__}: {error}"
    return unresolved(program, allow), None


def _paths(roots: list[Path]) -> list[Path]:
    files: list[Path] = []
    for root in roots:
        if root.is_dir():
            files.extend(sorted(root.rglob("*.poly")))
        elif root.suffix == ".poly":
            files.append(root)
    return files


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="name_resolution", description=__doc__.splitlines()[0]
    )
    parser.add_argument("roots", nargs="*", type=Path, default=[REPO / "examples"])
    parser.add_argument(
        "--check", action="store_true", help="exit non-zero when anything is unresolved"
    )
    parser.add_argument(
        "--no-host",
        action="store_true",
        help="do not accept the names the Python lane answers from the host",
    )
    args = parser.parse_args(argv)

    allow = set() if args.no_host else host_names()
    files = _paths([path if path.is_absolute() else REPO / path for path in args.roots])
    if not files:
        print("name-resolution: no .poly files under those roots")
        return 1

    total = 0
    unreadable = 0
    for path in files:
        findings, problem = scan(path, allow)
        shown = path.relative_to(REPO) if path.is_relative_to(REPO) else path
        if problem is not None:
            unreadable += 1
            print(f"{shown}: skipped ({problem})")
            continue
        for finding in findings:
            total += 1
            where = f"{shown}:{finding.line}" if finding.line else str(shown)
            print(f"{where}: unknown name `{finding.name}`")

    print(
        f"name-resolution: {len(files)} file(s), {total} unresolved, "
        f"{unreadable} not readable"
    )
    if args.check and total:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
