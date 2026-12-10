"""Fail when core code imports an experiment.

`docs/architecture-boundaries.md` draws the line: core is what a program's
meaning depends on, and the experiments — the cluster model, DST, hot patching,
the AArch64 JIT, the benches and fuzzers — must not be able to make a core gate
fail. The document asked for one concrete thing: an import rule. This is it.

An edge is a module under a core root importing a peripheral path by absolute
name. A justified edge goes in `tools/boundary-seams.json` with a reason: the
seam is then named, reviewed, and the only way the edge stays. An entry with no
reason aborts the run, and an entry that no longer matches an edge is reported,
so the list cannot quietly grow.

Usage:
    python tools/boundaries.py
    python tools/boundaries.py --json build/reports/boundaries.json
    python tools/boundaries.py --allow path/to/seams.json
"""

from __future__ import annotations

import argparse
import ast
import json
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SEAMS = Path(__file__).with_name("boundary-seams.json")

# Core, in the order `docs/architecture-boundaries.md` runs it: the compiler
# itself and the lowering paths that own a target's spelling.
CORE_ROOTS = ("compiler", "backends")

# Experiments that live in this repository. Each entry names the experiment the
# document lists, not a directory that merely happens to exist beside core.
PERIPHERAL = (
    "distributed",  # the cluster and split-brain model
    "swarm",
    "diagnostics",  # experiment rollout tables
    "runtime.hotpatch",  # hot patching and its runtime
    "runtime.concurrency",  # the DST and concurrency experiments
    "security",  # the sandbox experiments
    "zig",  # the Zig lane, including its rollout tables
    "bench",
    "benchmarks",
    "proofs",
    "regression",
    "debug",
    "matrix",
    "native_pillars",
    "bootstrap",
    "framework_functions",
)


@dataclass(frozen=True)
class Edge:
    """One `core module -> peripheral path` import, as written in the source."""

    module: str
    imported: str

    def key(self) -> str:
        return f"{self.module} -> {self.imported}"


@dataclass(frozen=True)
class Seam:
    """A reviewed permission for one edge, with the reason it is allowed."""

    module: str
    imported: str
    reason: str

    def key(self) -> str:
        return Edge(self.module, self.imported).key()


def _peripheral(module: str) -> bool:
    """True when *module* is, or sits under, one of the peripheral paths."""
    for path in PERIPHERAL:
        if module == path or module.startswith(path + "."):
            return True
    return False


def _imported_modules(tree: ast.AST) -> list[str]:
    """Every absolute module name a file imports, at any nesting depth."""
    names: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
            names.append(node.module)
    return names


def scan(root: Path, roots: tuple[str, ...] = CORE_ROOTS) -> list[Edge]:
    """Collect every core-to-peripheral import under *root*."""
    edges: list[Edge] = []
    for name in roots:
        directory = root / name
        if not directory.is_dir():
            continue
        for path in sorted(directory.rglob("*.py")):
            relative = path.relative_to(root).as_posix()
            try:
                tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            except SyntaxError as error:
                raise SystemExit(
                    f"boundaries: cannot parse {relative}: {error}"
                ) from error
            for imported in _imported_modules(tree):
                if _peripheral(imported):
                    edges.append(Edge(relative, imported))
    return edges


def load_seams(path: Path) -> tuple[list[Seam], list[str]]:
    """Read the seam list, returning the seams and every problem with it."""
    if not path.is_file():
        return [], []
    payload = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(payload, list):
        return [], [f"seams: {path.name} must hold a list"]
    seams: list[Seam] = []
    problems: list[str] = []
    for index, raw in enumerate(payload):
        if not isinstance(raw, dict):
            problems.append(f"seams[{index}]: entry must be an object")
            continue
        module = raw.get("module")
        imported = raw.get("imported")
        reason = raw.get("reason")
        if not isinstance(module, str) or not module:
            problems.append(f"seams[{index}]: needs a 'module'")
            continue
        if not isinstance(imported, str) or not imported:
            problems.append(f"seams[{index}]: needs an 'imported'")
            continue
        if not isinstance(reason, str) or not reason.strip():
            problems.append(f"seams[{index}]: {module} -> {imported} has no reason")
            continue
        seams.append(Seam(module, imported, reason.strip()))
    return seams, problems


def audit(edges: list[Edge], seams: list[Seam]) -> tuple[list[Edge], list[Seam]]:
    """Return the imports no seam allows, and the seams no import needs."""
    allowed = {seam.key() for seam in seams}
    unseamed = [edge for edge in edges if edge.key() not in allowed]
    present = {edge.key() for edge in edges}
    stale = [seam for seam in seams if seam.key() not in present]
    return unseamed, stale


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--allow", type=Path, default=SEAMS)
    parser.add_argument("--json", type=Path, help="write the report here")
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args(argv)

    edges = scan(args.root)
    seams, problems = load_seams(args.allow)
    unseamed, stale = audit(edges, seams)

    for problem in problems:
        print(f"boundaries: {problem}", file=sys.stderr)
    for seam in stale:
        print(
            f"boundaries: seam {seam.key()} matches no import any more",
            file=sys.stderr,
        )
    for edge in unseamed:
        print(f"boundaries: {edge.key()} crosses the line", file=sys.stderr)

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(
            json.dumps(
                {
                    "seams": [
                        {"module": seam.module, "imported": seam.imported}
                        for seam in seams
                    ],
                    "unseamed": [
                        {"module": edge.module, "imported": edge.imported}
                        for edge in unseamed
                    ],
                },
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )

    failures = len(problems) + len(stale) + len(unseamed)
    if failures:
        print(f"boundaries: {failures} problem(s)", file=sys.stderr)
        return 1
    print(f"boundaries: {len(edges)} seam(s), no core module imports an experiment")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
