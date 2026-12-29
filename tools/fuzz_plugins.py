"""Plugin interface: custom oracle, mutator, label collector (item 49)."""

from __future__ import annotations

from typing import Protocol


class Oracle(Protocol):
    def check(self, source: str, result: object) -> bool: ...


class Mutator(Protocol):
    def mutate(self, source: str) -> str: ...


class LabelCollector(Protocol):
    def collect(self, source: str) -> set[str]: ...


_PLUGINS: dict[str, list] = {"oracle": [], "mutator": [], "label_collector": []}


def register(kind: str, plugin: object) -> None:
    _PLUGINS.setdefault(kind, []).append(plugin)


def get(kind: str) -> list:
    return list(_PLUGINS.get(kind, []))


def run_oracles(source: str, result: object) -> bool:
    return all(p.check(source, result) for p in get("oracle"))


def run_mutators(source: str) -> list[str]:
    out = []
    for m in get("mutator"):
        try:
            out.append(m.mutate(source))
        except Exception:  # noqa: S110
            pass
    return out


def run_collectors(source: str) -> set[str]:
    out: set[str] = set()
    for c in get("label_collector"):
        try:
            out |= c.collect(source)
        except Exception:  # noqa: S110
            pass
    return out
