"""Deterministic allocator model with exact N-th failure and budget caps.

``FaultSchedule(fail_after=n)`` fails the 1-based ``n``-th allocation attempt.
``budget=b`` allows at most ``b`` allocation units in total before raising
:class:`InjectedOOM`.  Both are pure functions of the schedule: the same
operation with the same schedule always fails at the same point.
"""

from __future__ import annotations

from dataclasses import dataclass


class InjectedOOM(MemoryError):
    """Raised at a scheduled allocation failure."""

    def __init__(self, message: str, *, attempt: int, used: int) -> None:
        super().__init__(message)
        self.attempt = attempt
        self.used = used


@dataclass(frozen=True)
class FaultSchedule:
    """One deterministic fault schedule."""

    fail_after: int | None = None
    budget: int | None = None
    note: str = ""

    def __post_init__(self) -> None:
        if self.fail_after is not None and (
            isinstance(self.fail_after, bool) or not isinstance(self.fail_after, int)
        ):
            raise TypeError("fail_after must be an int or None")
        if self.fail_after is not None and self.fail_after < 1:
            raise ValueError("fail_after must be >= 1 (1 fails the first allocation)")
        if self.budget is not None and (
            isinstance(self.budget, bool) or not isinstance(self.budget, int)
        ):
            raise TypeError("budget must be an int or None")
        if self.budget is not None and self.budget < 0:
            raise ValueError("budget must be >= 0")

    def label(self) -> str:
        if self.fail_after is not None:
            return f"fail_after({self.fail_after})"
        if self.budget is not None:
            return f"budget({self.budget})"
        return "no_fault"


class FaultAllocator:
    """Allocation counter that raises :class:`InjectedOOM` per its schedule."""

    def __init__(
        self,
        schedule: FaultSchedule | None = None,
        *,
        fail_after: int | None = None,
        budget: int | None = None,
    ) -> None:
        if schedule is not None and (fail_after is not None or budget is not None):
            raise ValueError("pass either schedule or fail_after/budget, not both")
        if schedule is None:
            schedule = FaultSchedule(fail_after=fail_after, budget=budget)
        self.schedule = schedule
        self.attempts = 0
        self.used = 0
        self.peak = 0
        self.tags: list[str] = []

    def alloc(self, units: int = 1, tag: str = "alloc") -> int:
        if units < 1:
            raise ValueError("allocation units must be >= 1")
        self.attempts += 1
        self.tags.append(tag)
        schedule = self.schedule
        if schedule.fail_after is not None and self.attempts == schedule.fail_after:
            raise InjectedOOM(
                f"injected OOM at allocation {self.attempts} ({tag})",
                attempt=self.attempts,
                used=self.used,
            )
        if schedule.budget is not None and self.used + units > schedule.budget:
            raise InjectedOOM(
                f"injected OOM: budget {schedule.budget} exceeded "
                f"({self.used}+{units}, {tag})",
                attempt=self.attempts,
                used=self.used,
            )
        self.used += units
        self.peak = max(self.peak, self.used)
        return units

    def reset(self) -> None:
        self.attempts = 0
        self.used = 0
        self.peak = 0
        self.tags.clear()


def make_stress_schedules(
    max_allocations: int,
    *,
    budgets: tuple[int, ...] | None = None,
) -> tuple[FaultSchedule, ...]:
    """Return deterministic schedules covering every N-th allocation.

    ``budgets`` defaults to the allocation counts ``0..max_allocations``; pass
    a smaller tuple for the smoke lane.
    """
    if max_allocations < 0:
        raise ValueError("max_allocations must be >= 0")
    schedules = [
        FaultSchedule(fail_after=index, note="exact-nth")
        for index in range(1, max_allocations + 1)
    ]
    budget_values = (
        tuple(range(max_allocations + 1))
        if budgets is None
        else tuple(sorted(set(budgets)))
    )
    schedules.extend(
        FaultSchedule(budget=value, note="budget-cap") for value in budget_values
    )
    return tuple(schedules)


def smoke_fail_points(total: int) -> tuple[int, ...]:
    """Pick a small deterministic set of fail points for fast runs."""
    if total <= 0:
        return ()
    points = {1, total, max(1, total // 2)}
    return tuple(sorted(points))
