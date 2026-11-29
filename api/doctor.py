"""Report which tools this machine actually has.

`polyglot doctor` answers one question — can this machine run the language —
and a second one — which optional lanes are available. It never fails because
an optional tool is missing: the Python backend has no external dependency, so
a host with only Python is a working host.
"""

from __future__ import annotations

import shutil
import subprocess
import sys
from dataclasses import dataclass


@dataclass(frozen=True)
class Tool:
    name: str
    command: tuple[str, ...]
    lane: str
    required: bool = False


TOOLS: tuple[Tool, ...] = (
    Tool("python", (sys.executable, "--version"), "python"),
    Tool("cargo", ("cargo", "--version"), "native"),
    Tool("rustc", ("rustc", "--version"), "native"),
    Tool("zig", ("zig", "version"), "zig"),
    Tool("wasmtime", ("wasmtime", "--version"), "wasm"),
    Tool("cc", ("cc", "--version"), "c99"),
    Tool("valgrind", ("valgrind", "--version"), "c99 leak gate"),
)


def _version(tool: Tool) -> str | None:
    """Run the probe and return its first line, or None when it is absent."""
    if not shutil.which(tool.command[0]):
        return None
    try:
        result = subprocess.run(
            list(tool.command),
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    text = (result.stdout or result.stderr).strip().splitlines()
    return text[0].strip() if text else "unknown version"


def inspect_tools() -> list[tuple[str, str, str | None]]:
    """Return ``(name, lane, version-or-None)`` for every probe."""
    rows: list[tuple[str, str, str | None]] = []
    for tool in TOOLS:
        rows.append((tool.name, tool.lane, _version(tool)))
    return rows


def doctor_report() -> tuple[list[str], bool]:
    """Build the report and say whether the Python lane is usable."""
    lines = ["polyglot doctor", ""]
    python_ok = True
    for name, lane, version in inspect_tools():
        if version is None:
            lines.append(f"  {name:<10} not found        ({lane} lane)")
            if name == "python":
                python_ok = False
        else:
            lines.append(f"  {name:<10} {version:<24} ({lane} lane)")
    lines.append("")
    if python_ok:
        lines.append(
            "python lane: available — `polyglot run` works without any other tool"
        )
    else:
        lines.append("python lane: unavailable — the interpreter probe failed")
    lines.append(
        "other lanes are optional: a missing tool disables that backend, not the language"
    )
    return lines, python_ok


def main() -> int:
    lines, ok = doctor_report()
    for line in lines:
        print(line)
    return 0 if ok else 1
