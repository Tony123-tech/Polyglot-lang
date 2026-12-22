"""One entry point for both fuzzers: `python tools/fuzz.py --explore`.

The campaign lives in two files, and which one an argument belongs to is not
something a caller should have to remember:

* `tools/fuzz_driver.py` runs the layered driver (`--mode fast|deep|sanity|
  explore`, rounds, the store, the corpus). `--explore` is this file's spelling
  of `--mode explore`.
* `tools/fast_fuzz.py` owns the flags that only make sense against a directory
  of saved cases: `--replay`, `--baseline`, `--seed`/`--cases` sweeps.

So this wrapper reads the mode words and the replay shape, then hands the rest
through unchanged. It adds no behaviour of its own: an unknown flag still fails
the same way, and the driver still refuses an impossible target.
"""

from __future__ import annotations

import sys
from collections.abc import Sequence
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tools import fast_fuzz, fuzz_driver

#: Words that select the driver from this file, mapped to the driver's own
#: `--mode` value. `--explore` is what the campaign notes call it.
MODES = {
    "--explore": "explore",
    "--deep": "deep",
    "--sanity": "sanity",
    "--fast": "fast",
}

#: Flags that belong to `fast_fuzz.py`, which owns a saved-case directory.
FAST_FLAGS = ("--replay", "--baseline", "--minimize")


def _split(argv: Sequence[str]) -> tuple[list[str], str | None]:
    """Return the driver arguments and the mode this wrapper chose.

    A `--mode` written by hand wins over `--explore`, so a caller that spells
    out the driver's own flag keeps the driver's own meaning.
    """
    driver_args: list[str] = []
    mode: str | None = None
    explicit = any(arg == "--mode" or arg.startswith("--mode=") for arg in argv)
    for arg in argv:
        chosen = MODES.get(arg)
        if chosen is not None:
            if mode is None and not explicit:
                mode = chosen
                driver_args.extend(["--mode", chosen])
            continue
        driver_args.append(arg)
    return driver_args, mode


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if args and args[0] == "replay":
        return fast_fuzz._main(["--replay", *args[1:]])
    if any(arg in FAST_FLAGS or arg.startswith("--replay=") for arg in args):
        return fast_fuzz._main(args)
    driver_args, _mode = _split(args)
    return fuzz_driver._main(driver_args)


if __name__ == "__main__":
    raise SystemExit(main())
