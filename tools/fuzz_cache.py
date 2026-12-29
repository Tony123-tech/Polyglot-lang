"""The coverage cache the fast fuzzer reads before it generates anything.

Two questions are expensive to answer from scratch and cheap to remember:

* which lowering branch labels exist (they move whenever a lane gains a
  method), and
* which of those a previous run already reached.

The cache is keyed by a content hash of ``compiler/lowering``.  When a lane or
the IR changes, the labels are rebuilt from the new source; the hit set keeps
everything whose label still exists, so a new method arrives *uncovered* and
the scheduler can aim at it without being told.

The cache lives under ``build/fuzz`` — a run artifact, not a repository file.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_CACHE = Path("build") / "fuzz" / "coverage.json"
LANE_FILES = ("python_lane.py", "c99_lane.py", "zig_lane.py")
METHOD_PREFIXES = (
    "expr_",
    "stmt_",
    "item_",
    "pattern_",
    "block_",
    "branch_",
    "chain_",
    "payload_",
    "enum_",
    "vec_",
    "result_",
    "option_",
    "struct_",
    "function",
    "method",
    "const",
    "params",
    "value",
    "wrap",
    "printf",
    "c_type",
    "py_",
)
_CLASS = re.compile(r"^class ([A-Z][A-Za-z0-9_]*)", re.MULTILINE)
_DEF = re.compile(r"^    def ([a-zA-Z_][A-Za-z0-9_]*)\(", re.MULTILINE)


@dataclass
class Guide:
    """Discovery results plus what previous runs already reached."""

    source_hash: str = ""
    targets: list[str] = field(default_factory=list)
    hits: list[str] = field(default_factory=list)
    runs: int = 0
    cases: int = 0
    rebuilds: int = 0

    @property
    def uncovered(self) -> list[str]:
        """Targets no run has reached yet."""
        seen = set(self.hits)
        return [label for label in self.targets if label not in seen]

    def coverage(self) -> float:
        """Share of discovered labels a run has reached."""
        if not self.targets:
            return 0.0
        return len(set(self.hits)) / len(self.targets)

    def weight_for(self, expects: tuple[str, ...]) -> int:
        """How much this seed deserves attention: 9 when a label it aims at is new.

        A missing label should pull its seed into the sample much more often
        than a settled one. The old factor of 3 left new item, await and
        pattern seeds competing almost evenly with the 60+ seeds that were
        already covered, so a short run rarely reached them.
        """
        gap = self.uncovered
        if not gap:
            return 1
        for expect in expects:
            for label in gap:
                if expect in label:
                    return 9
        return 1

    def as_dict(self) -> dict[str, object]:
        """JSON-stable body of the cache file."""
        return {
            "source_hash": self.source_hash,
            "targets": self.targets,
            "hits": self.hits,
            "runs": self.runs,
            "cases": self.cases,
            "rebuilds": self.rebuilds,
            "coverage": round(self.coverage(), 4),
        }


def root_of(repo: Path) -> Path:
    """Return the package directory the labels are read from."""
    return repo / "compiler" / "lowering"


def source_hash(repo: Path) -> str:
    """Hash every file the labels are derived from, so a change forces a rebuild."""
    digest = hashlib.sha256()
    for path in sorted(root_of(repo).rglob("*.py")):
        digest.update(path.relative_to(repo).as_posix().encode("utf-8"))
        digest.update(path.read_bytes())
    return digest.hexdigest()[:16]


def discover_targets(repo: Path) -> list[str]:
    """List the branch labels: one per IR node class, one per lane method."""
    #: IR classes that are never constructed by a valid program: base classes
    #: are credited through their subclasses (see fast_fuzz._instrument_ir),
    #: method references are rewritten to closures at parse time, and the
    #: Unsupported nodes only appear for lowering holes.
    _DEAD_IR = {"EMethodRef", "IUnsupported", "SUnsupported"}
    labels: list[str] = []
    ir_path = root_of(repo) / "ir.py"
    if ir_path.exists():
        labels.extend(
            f"ir:{name}"
            for name in _CLASS.findall(ir_path.read_text(encoding="utf-8"))
            if name not in _DEAD_IR
        )
    for filename in LANE_FILES:
        path = root_of(repo) / "codegen" / filename
        if not path.exists():
            continue
        lane = filename.removesuffix("_lane.py")
        for name in _DEF.findall(path.read_text(encoding="utf-8")):
            if name.startswith(METHOD_PREFIXES):
                labels.append(f"{lane}:{name}")
    return sorted(set(labels))


def load(path: Path = DEFAULT_CACHE, *, repo: Path = Path(".")) -> Guide:
    """Read the cache, rebuilding the labels when the lowering source moved."""
    guide = Guide()
    if path.exists():
        try:
            body = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            body = {}
        guide = Guide(
            source_hash=str(body.get("source_hash", "")),
            targets=list(body.get("targets", [])),
            hits=list(body.get("hits", [])),
            runs=int(body.get("runs", 0)),
            cases=int(body.get("cases", 0)),
            rebuilds=int(body.get("rebuilds", 0)),
        )
    current = source_hash(repo)
    fresh = discover_targets(repo)
    if guide.source_hash != current or not guide.targets:
        guide.rebuilds += 1
        guide.source_hash = current
        guide.targets = fresh
        guide.hits = [label for label in guide.hits if label in set(fresh)]
    elif set(fresh) != set(guide.targets):
        guide.rebuilds += 1
        guide.targets = fresh
        guide.hits = [label for label in guide.hits if label in set(fresh)]
    return guide


def save(guide: Guide, path: Path = DEFAULT_CACHE) -> None:
    """Write the cache atomically, creating its directory on demand."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(
        json.dumps(guide.as_dict(), indent=2, sort_keys=True), encoding="utf-8"
    )
    temporary.replace(path)


def merge_hits(guide: Guide, hits: set[str], cases: int, runs: int = 1) -> Guide:
    """Fold one run's reached labels into the cache."""
    known = set(guide.hits)
    known.update(hits)
    guide.hits = sorted(known)
    guide.cases += cases
    guide.runs += runs
    return guide


__all__ = [
    "DEFAULT_CACHE",
    "Guide",
    "discover_targets",
    "load",
    "merge_hits",
    "save",
    "source_hash",
]
