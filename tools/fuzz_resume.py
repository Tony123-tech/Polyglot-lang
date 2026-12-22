"""Where a campaign stopped, so the next run continues instead of repeating.

The report answers "what has been found". This answers "how much of the budget
has been spent": without it, a run interrupted at 30,000 of 50,000 cases costs
the next run the whole 50,000 again, and the only way to spend a budget across
several sittings is to under-ask every time.

The state is deliberately small — a budget, a mode and how far into it the
campaign got. It is not the corpus (that is on disk already, each harvested
seed written as it was found) and not the store (that is `state.json`). What
lives here is the one thing neither of them keeps: the remaining allowance.
"""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: Bumped when a stored state can no longer be read as the same kind of budget.
SCHEMA = 1


def _stamp() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S")


@dataclass
class ResumeState:
    """How much of one budget a previous run already spent."""

    schema: int = SCHEMA
    compiler_version: str = ""
    mode: str = "fast"
    cases_target: int = 0
    seconds_target: float = 0.0
    cases_done: int = 0
    seconds_done: float = 0.0
    status: str = "interrupted"
    updated_at: str = field(default_factory=_stamp)

    def remaining_cases(self) -> int:
        return max(0, self.cases_target - self.cases_done)

    def remaining_seconds(self) -> float:
        return max(0.0, self.seconds_target - self.seconds_done)

    def done(self) -> bool:
        """A budget is spent when either half of it has run out."""
        return self.remaining_cases() == 0 or self.remaining_seconds() <= 0.0

    def to_json(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "compiler_version": self.compiler_version,
            "mode": self.mode,
            "cases_target": self.cases_target,
            "seconds_target": self.seconds_target,
            "cases_done": self.cases_done,
            "seconds_done": round(self.seconds_done, 2),
            "status": self.status,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_json(cls, data: dict[str, Any]) -> ResumeState:
        return cls(
            schema=int(data.get("schema", 0)),
            compiler_version=str(data.get("compiler_version", "")),
            mode=str(data.get("mode", "fast")),
            cases_target=int(data.get("cases_target", 0)),
            seconds_target=float(data.get("seconds_target", 0.0)),
            cases_done=int(data.get("cases_done", 0)),
            seconds_done=float(data.get("seconds_done", 0.0)),
            status=str(data.get("status", "interrupted")),
            updated_at=str(data.get("updated_at", "")),
        )


def load(path: Path) -> tuple[ResumeState | None, str | None]:
    """Read a resume state, or say why it cannot be continued."""
    if not path.is_file():
        return None, None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, f"{path} is unreadable; starting a new campaign"
    if not isinstance(data, dict):
        return None, f"{path} is not a resume state; starting a new campaign"
    if int(data.get("schema", 0)) != SCHEMA:
        return None, (
            f"{path} was written with schema {data.get('schema')}, "
            f"this driver writes {SCHEMA}; starting a new campaign"
        )
    state = ResumeState.from_json(data)
    if state.done():
        return None, f"{path} describes a spent budget; starting a new campaign"
    return state, None


def incompatible(
    state: ResumeState, *, mode: str, version: str, force: bool = False
) -> str | None:
    """Why this state cannot be continued, or `None` when it can.

    A mode change is the sharp one: `fast` and `explore` walk different code
    (one runs the lanes, one credits refusals to coverage), so half of each is
    not half of either. A version change is softer — the budget is still a
    budget — but the cases before and after measure different compilers, which
    is a campaign a reader would misread — so `force` overrides that one only,
    never the mode.
    """
    if state.mode != mode:
        return f"the saved state is a `{state.mode}` campaign, not `{mode}`"
    if force:
        return None
    if state.compiler_version and version and state.compiler_version != version:
        return (
            f"the saved state is from compiler {state.compiler_version}, "
            f"this tree is {version}"
        )
    return None


def save(path: Path, state: ResumeState) -> Path:
    """Write the state atomically, so an interrupt cannot leave half a budget."""
    path.parent.mkdir(parents=True, exist_ok=True)
    state.updated_at = _stamp()
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(state.to_json(), indent=2) + "\n", encoding="utf-8")
    temp.replace(path)
    return path


def clear(path: Path) -> bool:
    """Forget the budget. Answers whether there was one to forget."""
    if not path.is_file():
        return False
    path.unlink()
    return True


__all__ = [
    "SCHEMA",
    "ResumeState",
    "clear",
    "incompatible",
    "load",
    "save",
]
