"""Run the five-minute tour in `docs/tour.md` step by step.

Every ```polyglot block that defines ``fn main`` is written to a temporary
directory and executed on the Python backend. When a ```text block follows it,
the printed output is compared with that block. Fragments without ``main`` are
shown as snippets and are not executed.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TOUR = ROOT / "docs" / "tour.md"

_SECTION = re.compile(r"^## (\d+)\. (.+)$", re.MULTILINE)
_POLYGLOT = re.compile(r"```polyglot\n(.*?)```", re.DOTALL)
_TEXT_AFTER = re.compile(r"\A\s*```text\n(.*?)```", re.DOTALL)


def _steps(text: str) -> list[tuple[int, str, list[tuple[str, str | None]]]]:
    """Return (number, title, [(polyglot source, expected text or None)])."""
    matches = list(_SECTION.finditer(text))
    out: list[tuple[int, str, list[tuple[str, str | None]]]] = []
    for index, match in enumerate(matches):
        end = matches[index + 1].start() if index + 1 < len(matches) else len(text)
        chunk = text[match.end() : end]
        blocks: list[tuple[str, str | None]] = []
        for block in _POLYGLOT.finditer(chunk):
            expected_match = _TEXT_AFTER.match(chunk[block.end() :])
            expected = expected_match.group(1) if expected_match else None
            blocks.append((block.group(1), expected))
        out.append((int(match.group(1)), match.group(2).strip(), blocks))
    return out


def run(tour_path: Path = TOUR) -> int:
    """Run each tour step; return 0 when every executed block matches."""
    text = tour_path.read_text(encoding="utf-8")
    failures = 0
    ran = 0
    with tempfile.TemporaryDirectory(prefix="polyglot-tour-") as tmp:
        directory = Path(tmp)
        for number, title, blocks in _steps(text):
            if not blocks:
                continue
            print(f"== Step {number}. {title} ==")
            for offset, (source, expected) in enumerate(blocks, start=1):
                print(f"--- source ({number}.{offset}) ---")
                print(source.rstrip())
                if "fn main" not in source:
                    print("(fragment, not run)")
                    print()
                    continue
                ran += 1
                path = directory / f"step{number}_{offset}.poly"
                path.write_text(source, encoding="utf-8")
                env = os.environ.copy()
                pythonpath = str(ROOT)
                if env.get("PYTHONPATH"):
                    pythonpath += os.pathsep + env["PYTHONPATH"]
                env["PYTHONPATH"] = pythonpath
                result = subprocess.run(
                    [sys.executable, "-m", "api.cli", "run", str(path)],
                    cwd=str(directory),
                    env=env,
                    capture_output=True,
                    text=True,
                    check=False,
                )
                actual = result.stdout.strip()
                if expected is not None:
                    want = expected.strip()
                    print("--- expected ---")
                    print(want)
                    print("--- output ---")
                    print(actual)
                    if result.returncode != 0 or actual != want:
                        failures += 1
                        if result.stderr.strip():
                            print(result.stderr.rstrip(), file=sys.stderr)
                        print("[FAIL]")
                    else:
                        print("[ok]")
                elif result.returncode != 0:
                    failures += 1
                    if result.stderr.strip():
                        print(result.stderr.rstrip(), file=sys.stderr)
                    print("[FAIL]")
                else:
                    print(f"--- output ---\n{actual or '(no output)'}\n[ok]")
                print()
    if failures:
        print(f"tour: {failures} of {ran} executed step(s) failed")
        return 1
    print(f"tour: {ran} executed step(s) matched")
    return 0
