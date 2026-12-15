"""Watch a long fuzz run without attaching to its process.

`fuzz_driver --progress` publishes an atomic JSON snapshot; this tool renders
one line for a terminal or `tmux`, and with `--follow` refreshes in place. A
missing file means the run has not reached its first checkpoint yet, not that
it died.
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path


def _duration(seconds: float) -> str:
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, secs = divmod(rest, 60)
    if hours:
        return f"{hours}h{minutes:02d}m"
    if minutes:
        return f"{minutes}m{secs:02d}s"
    return f"{secs}s"


def render(snapshot: dict) -> str:
    cases = int(snapshot.get("cases", 0))
    target = int(snapshot.get("target", 0))
    percent = (cases / target * 100) if target else 0.0
    rate = float(snapshot.get("rate", 0))
    eta = _duration(float(snapshot.get("eta_seconds", 0)))
    elapsed = _duration(float(snapshot.get("seconds", 0)))
    state = (
        "done"
        if snapshot.get("complete")
        else ("stopped" if snapshot.get("finished") else "running")
    )
    candidates = snapshot.get("candidates", [])
    fresh = ", ".join(
        f"{item.get('kind', '?')}:{item.get('fingerprint', '?')}"
        for item in candidates[-3:]
    )
    line = (
        f"{state:<7} {cases:>9,}/{target:<9,} {percent:5.1f}%  "
        f"{rate:6.1f}/s  elapsed {elapsed:<8} eta {eta:<7} "
        f"bugs {len(candidates)}"
    )
    if fresh:
        line += f"  latest {fresh}"
    return line


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("progress", type=Path)
    parser.add_argument("--follow", action="store_true", help="refresh until done")
    parser.add_argument("--interval", type=float, default=5.0)
    args = parser.parse_args(argv)

    last = ""
    while True:
        try:
            snapshot = json.loads(args.progress.read_text(encoding="utf-8"))
        except FileNotFoundError:
            line = f"waiting   no checkpoint yet at {args.progress}"
        except (OSError, json.JSONDecodeError) as error:
            line = f"error     cannot read {args.progress}: {error}"
        else:
            line = render(snapshot)
            if snapshot.get("finished") and not args.follow:
                print(line)
                return 0
            if snapshot.get("finished") and args.follow:
                print(line)
                return 0
        if line != last:
            print(line, flush=True)
            last = line
        if not args.follow:
            return 0
        time.sleep(max(1.0, args.interval))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
