"""Ask the package index what version exists, and print the command.

`polyglot upgrade` never installs anything. It reads `pyproject.toml` for the
current version, asks PyPI once with a timeout, and prints either the exact
`pip install -U` line or an offline message. That keeps a network call out of
the critical path and makes the command safe to run in a shell that has no
package manager at all.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_INDEX = "https://pypi.org/pypi/{name}/json"


def current_version(root: Path | None = None) -> str:
    path = (
        Path(root) if root is not None else Path(__file__).resolve().parent.parent
    ) / "pyproject.toml"
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if stripped.startswith("version") and "=" in stripped:
            return stripped.split("=", 1)[1].strip().strip('"').strip("'")
    return "unknown"


def latest_version(
    name: str = "polyglot-lang",
    *,
    timeout: float = 5.0,
    opener=urllib.request.urlopen,
    index: str = DEFAULT_INDEX,
) -> str | None:
    """The newest version on the index, or None when it cannot be reached."""
    try:
        with opener(index.format(name=name), timeout=timeout) as response:
            payload = json.loads(response.read().decode("utf-8"))
        version = payload.get("info", {}).get("version")
        return str(version) if version else None
    except (
        urllib.error.URLError,
        TimeoutError,
        OSError,
        ValueError,
        json.JSONDecodeError,
    ):
        return None


def install_command(name: str, version: str | None) -> str:
    pin = f"=={version}" if version else ""
    return f"pip install -U {name}{pin}"


def report(
    current: str, latest: str | None, *, name: str = "polyglot-lang"
) -> list[str]:
    lines = [f"current: {current}"]
    if latest is None:
        lines.append("latest:  unknown — the package index was unreachable")
        lines.append(f"when online: {install_command(name, None)}")
        lines.append("this command never installs anything itself")
        return lines
    lines.append(f"latest:  {latest}")
    if latest == current:
        lines.append("up to date; nothing to install")
    else:
        lines.append(f"upgrade: {install_command(name, latest)}")
    lines.append("this command never installs anything itself")
    return lines


def main() -> int:
    name = "polyglot-lang"
    lines = report(current_version(), latest_version(name), name=name)
    for line in lines:
        print(line)
    return 0


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
