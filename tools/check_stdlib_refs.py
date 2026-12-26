"""Warn when a bundled ``stdlib/*.poly`` module is never referenced.

A module that is not in ``tests/test_stdlib.py``'s ``MODULES`` list, not
``include!``d by ``std:prelude`` or another stdlib module, and not named as
``std:<name>`` by any test slips past the whole green test chain. This check
turns that gap into a warning and exits non-zero when one exists.
"""

from __future__ import annotations

import ast
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STDLIB = ROOT / "stdlib"
TEST_STDLIB = ROOT / "tests" / "test_stdlib.py"
TESTS = ROOT / "tests"


def _modules() -> list[str]:
    return sorted(path.stem for path in STDLIB.glob("*.poly"))


def _declared_modules() -> set[str]:
    """Read ``MODULES = (...)`` from tests/test_stdlib.py without importing it."""
    try:
        tree = ast.parse(TEST_STDLIB.read_text(encoding="utf-8"))
    except OSError:
        return set()
    names: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Assign):
            continue
        if not any(
            isinstance(target, ast.Name) and target.id == "MODULES"
            for target in node.targets
        ):
            continue
        try:
            value = ast.literal_eval(node.value)
        except (ValueError, SyntaxError):
            continue
        if isinstance(value, (list, tuple)):
            names.update(str(item) for item in value)
    return names


def _includes() -> dict[str, set[str]]:
    """Map each stdlib module to the stdlib modules it ``include!``s."""
    pattern = re.compile(r'include!\(\s*"std:([A-Za-z0-9_]+)"\s*\)')
    out: dict[str, set[str]] = {}
    for path in STDLIB.glob("*.poly"):
        text = path.read_text(encoding="utf-8")
        out[path.stem] = set(pattern.findall(text))
    return out


def _test_references(modules: list[str]) -> set[str]:
    patterns = {name: re.compile(rf"std:{re.escape(name)}\b") for name in modules}
    referenced: set[str] = set()
    for path in TESTS.glob("*.py"):
        try:
            text = path.read_text(encoding="utf-8")
        except OSError:
            continue
        for name, pattern in patterns.items():
            if pattern.search(text):
                referenced.add(name)
    return referenced


def main() -> int:
    modules = _modules()
    declared = _declared_modules()
    includes = _includes()
    referenced = _test_references(modules)
    included = {name for targets in includes.values() for name in targets}
    included.add("prelude")  # the entry point itself is always reachable
    missing = [
        name
        for name in modules
        if name not in declared and name not in included and name not in referenced
    ]
    if missing:
        for name in missing:
            print(
                f"warning: stdlib/{name}.poly is not in tests/test_stdlib.py "
                "MODULES, not included by std:prelude or another module, and "
                "not referenced by any test",
                file=sys.stderr,
            )
        print(
            f"stdlib-refs: {len(missing)} unreferenced module(s) of {len(modules)}",
            file=sys.stderr,
        )
        return 1
    print(f"stdlib-refs: {len(modules)} stdlib modules are referenced")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
