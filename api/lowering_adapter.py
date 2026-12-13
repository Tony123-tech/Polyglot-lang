"""The seam contract as data: what each lane must still do for each feature.

Phase 2 put the markers in `lowering_diff.FEATURES`, next to the code that
checks them. Phase 3 moves them here so three readers can share one table:
the diff, the coverage report, and the allowlist validator. A lane that
changes its seam now breaks one table instead of three literals.

A `Surface` says three things:

- the feature name the reference tree uses (`OptionalChain`),
- the seams each lane's output must still contain (`_opt_chain(`),
- whether the contract is *erasure* rather than a seam (`UnitLiteral`: the
  unit suffix must not survive as `10_ms`).

The table is pinned by tests: `tests/test_lowering_diff.py` checks that every
`reference_kind` really appears in the reference tree, and
`tests/test_lowering_adapter.py` checks the table's shape, so a typo in a
marker is a test failure rather than a silent pass on a stale seam.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

#: Lanes the report knows how to read. A third lane joins by adding an entry
#: to every surface's `seams`, not by branching inside the diff.
LANES: tuple[str, ...] = ("python", "rust")


@dataclass(frozen=True)
class Surface:
    """One R1 feature and the seam each lane promised to keep."""

    feature: str
    reference_kind: str
    seams: Mapping[str, tuple[str, ...]]
    erasure: bool = False

    def seam(self, lane: str) -> tuple[str, ...]:
        if lane not in self.seams:
            raise KeyError(f"{self.feature} has no seam for lane {lane}")
        return self.seams[lane]


SURFACES: tuple[Surface, ...] = (
    Surface(
        feature="OptionalChain",
        reference_kind="OptionalChain",
        seams={
            "python": ("_opt_chain(",),
            "rust": ("Option::None => Option::None",),
        },
    ),
    Surface(
        feature="RecordUpdate",
        reference_kind="RecordUpdate",
        seams={
            "python": ("_struct_with(",),
            "rust": ("let mut _with_",),
        },
    ),
    Surface(
        feature="GuardBind",
        reference_kind="GuardBind",
        seams={
            "python": ("_polyglot_guard_",),
            "rust": ("let Some(",),
        },
    ),
    Surface(
        feature="GuardCheck",
        reference_kind="GuardCheck",
        seams={
            "python": ("if not ",),
            "rust": ("if !(",),
        },
    ),
    Surface(
        feature="UnitLiteral",
        reference_kind="UnitLiteral",
        seams={"python": (), "rust": ()},
        erasure=True,
    ),
)

_BY_FEATURE = {surface.feature: surface for surface in SURFACES}


def features() -> tuple[str, ...]:
    """Every feature in the table, in report order."""
    return tuple(surface.feature for surface in SURFACES)


def surface(feature: str) -> Surface:
    """The surface named `feature`; a KeyError is a caller's typo."""
    return _BY_FEATURE[feature]


def seam(feature: str, lane: str) -> tuple[str, ...]:
    """The markers `lane` must still contain for `feature`."""
    return surface(feature).seam(lane)


def erased() -> tuple[str, ...]:
    """Features whose only contract is that their marker disappears."""
    return tuple(item.feature for item in SURFACES if item.erasure)


def versions() -> list[dict[str, object]]:
    """A serializable view, for the coverage report and golden snapshots."""
    return [
        {
            "feature": item.feature,
            "reference_kind": item.reference_kind,
            "erasure": item.erasure,
            "seams": {lane: list(item.seam(lane)) for lane in LANES},
        }
        for item in SURFACES
    ]
