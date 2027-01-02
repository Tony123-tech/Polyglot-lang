"""Atheris fuzz harness for the lexer and parser.

The file is intentionally not named ``test_*.py``: pytest must not collect it.
CI runs it on Linux x86_64, where the Atheris wheel exists:

    python tools/atheris_parser.py -max_total_time=60

A crash is a parser bug; a diagnostic (any exception the lexer/parser raises
with a code) is a normal refusal and is ignored.
"""

from __future__ import annotations

import sys
from pathlib import Path

_REPO = str(Path(__file__).resolve().parent.parent)
if _REPO not in sys.path:
    sys.path.insert(0, _REPO)


def main(argv: list[str] | None = None) -> int:
    """Start the fuzzer, or explain how to install it when it is absent."""
    try:
        import atheris
    except ImportError:
        print(
            "error: atheris is not installed; install it on Linux x86_64 with "
            "`pip install atheris`",
            file=sys.stderr,
        )
        return 2

    from compiler.core.lexer import LexError, lex
    from compiler.core.parser import ParseError, parse

    def fuzz(data: bytes) -> None:
        text = data.decode("utf-8", errors="replace")
        try:
            parse(lex(text))
        except (LexError, ParseError, ValueError, TypeError, OSError, UnicodeError, SyntaxError):
            return

    atheris.Setup([sys.argv[0], *(argv or sys.argv[1:])], fuzz)
    atheris.Fuzz()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
