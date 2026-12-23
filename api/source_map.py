"""Generated-to-source line maps shared by debuggers and build sidecars.

Every backend emits code in a textual or AST form whose line numbers are not the
`.poly` line numbers. A :class:`SourceMap` records the origin `(line, column)`
for each generated line so diagnostics, debugger stops and panic reports can
name the source line the author wrote.

The map is intentionally small and JSON-serialisable: backends that already
carry a mapping (Rust's ``line_map``, WASM's per-function map) can expose it in
the same shape, and Python's AST locations can be turned into one directly.
"""

from __future__ import annotations

import json
from collections.abc import Iterator, Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SOURCE_MAP_FORMAT = "polyglot-source-map/v1"


@dataclass
class SourceMap:
    """A mapping from generated line numbers to original source positions.

    Lines are 1-based, matching compilers and editors. Entries may also carry a
    generated column and an originating node type/name for inspector use.
    """

    source: str = ""
    entries: dict[int, tuple[int, int | None]] = field(default_factory=dict)
    nodes: dict[int, str] = field(default_factory=dict)

    def add(
        self,
        generated_line: int,
        source_line: int,
        source_col: int | None = None,
        *,
        node: str | None = None,
    ) -> None:
        if generated_line <= 0:
            return
        self.entries[int(generated_line)] = (
            int(source_line),
            None if source_col is None else int(source_col),
        )
        if node is not None:
            self.nodes[int(generated_line)] = node

    def map_line(self, generated_line: int) -> tuple[int, int | None] | None:
        return self.entries.get(int(generated_line))

    def line(self, generated_line: int, default: int = 0) -> int:
        entry = self.map_line(generated_line)
        return default if entry is None else entry[0]

    def column(self, generated_line: int) -> int | None:
        entry = self.map_line(generated_line)
        return None if entry is None else entry[1]

    def items(self) -> Iterator[tuple[int, tuple[int, int | None]]]:
        return iter(sorted(self.entries.items()))

    def __bool__(self) -> bool:
        return bool(self.entries)

    def __len__(self) -> int:
        return len(self.entries)

    def to_dict(self) -> dict[str, Any]:
        rows = []
        for generated_line, (source_line, source_col) in sorted(self.entries.items()):
            row: dict[str, Any] = {
                "generated_line": generated_line,
                "source_line": source_line,
            }
            if source_col is not None:
                row["source_col"] = source_col
            if generated_line in self.nodes:
                row["node"] = self.nodes[generated_line]
            rows.append(row)
        return {"format": SOURCE_MAP_FORMAT, "source": self.source, "lines": rows}

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any], *, source: str = "") -> SourceMap:
        result = cls(source=str(payload.get("source", source)))
        rows = payload.get("lines", [])
        if isinstance(rows, Mapping):
            # Compatibility with the pre-v1 ``{gen_line: [line, col]}`` shape.
            for key, value in rows.items():
                try:
                    line = int(key)
                except (TypeError, ValueError):
                    continue
                if isinstance(value, Mapping):
                    result.add(
                        line,
                        int(value.get("line", 0)),
                        value.get("col"),
                        node=value.get("node"),
                    )
                elif isinstance(value, (tuple, list)) and value:
                    result.add(
                        line,
                        int(value[0]),
                        value[1] if len(value) > 1 else None,
                    )
            return result
        for row in rows:
            if not isinstance(row, Mapping):
                continue
            result.add(
                int(row.get("generated_line", 0)),
                int(row.get("source_line", 0)),
                row.get("source_col"),
                node=row.get("node"),
            )
        return result

    def to_json(self, *, indent: int | None = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, sort_keys=True) + "\n"

    @classmethod
    def from_json(cls, text: str, *, source: str = "") -> SourceMap:
        return cls.from_dict(json.loads(text), source=source)

    def save(self, path: str | Path) -> Path:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(self.to_json(), encoding="utf-8")
        return destination

    @classmethod
    def load(cls, path: str | Path) -> SourceMap:
        return cls.from_json(Path(path).read_text(encoding="utf-8"))

    @classmethod
    def from_rust_line_map(
        cls,
        line_map: Mapping[int, tuple[int, int]],
        *,
        source: str = "",
    ) -> SourceMap:
        result = cls(source=source)
        for generated_line, (source_line, source_col) in line_map.items():
            result.add(int(generated_line), int(source_line), int(source_col))
        return result

    @classmethod
    def from_wasm_functions(
        cls,
        functions: Mapping[str, Mapping[str, Any]],
        *,
        source: str = "",
    ) -> SourceMap:
        result = cls(source=source)
        for name, entry in functions.items():
            if not isinstance(entry, Mapping):
                continue
            line = entry.get("line")
            if not isinstance(line, int) or line <= 0:
                continue
            result.entries[line] = (
                int(entry.get("source_line", line)),
                entry.get("col"),
            )
            result.nodes[line] = str(name)
        return result


def source_line_map(
    generated_lines: list[str],
    source_lines: list[str],
    *,
    source: str = "",
) -> SourceMap:
    """Best-effort line map for generated text that embeds source lines.

    This is a fallback for small generators (for example a single-function
    generated C/Zig file where the emitter copies a source statement unchanged):
    a line already present verbatim in the source is mapped to its first source
    line. Emitters that know the origin should call :meth:`SourceMap.add` while
    writing instead of relying on this heuristic.
    """
    first_seen: dict[str, int] = {}
    for index, text in enumerate(source_lines, start=1):
        stripped = text.strip()
        if stripped and stripped not in first_seen:
            first_seen[stripped] = index
    result = SourceMap(source=source)
    for index, text in enumerate(generated_lines, start=1):
        stripped = text.strip()
        if stripped in first_seen:
            result.add(index, first_seen[stripped])
    return result
