"""Audit the repo for CJK characters inside source comments.

Rule this enforces: code comments stay English. Chinese is fine in user-facing
strings, docs, and test fixtures; it is not fine in a comment.

Usage:
    python3 tools/audit_comments.py            # report, exit 1 if any found
    python3 tools/audit_comments.py --verbose  # also list CJK outside comments
"""

from __future__ import annotations

import pathlib
import re
import sys
import tokenize

HAN = re.compile(r"[\u2e80-\u9fff\uf900-\ufaff\U00020000-\U0002ffff]")

# A comment may quote a CJK string that really is in the product (a UI label,
# a message key). Quoting it inside backticks is allowed; writing the comment
# itself in Chinese is not. Strip code spans before looking for prose.
CODE_SPAN = re.compile(r"``.+?``|`[^`]*`")


def prose(text: str) -> str:
    """Drop quoted code spans so only the comment's own words remain."""
    return CODE_SPAN.sub(" ", text)


# extension -> (line comment token(s), supports /* */ blocks)
SYNTAX = {
    ".py": ("python", None),
    ".ll": ((";",), True),
    ".poly": (("//",), True),
    ".rs": (("//",), True),
    ".zig": (("//",), False),
    ".c": (("//",), True),
    ".h": (("//",), True),
    ".js": (("//",), True),
    ".sh": (("#",), False),
    ".bash": (("#",), False),
    ".fish": (("#",), False),
    ".toml": (("#",), False),
    ".yaml": (("#",), False),
    ".yml": (("#",), False),
}

HASH_NAMES = {"Makefile", "Dockerfile"}

SKIP_DIRS = {
    ".git",
    "__pycache__",
    "node_modules",
    ".venv",
    "build",
    ".mypy_cache",
    ".pytest_cache",
    ".artifacts",
    ".ruff_cache",
}


def walk(root: pathlib.Path):
    """Yield every file under `root`, pruning SKIP_DIRS before descending.

    `root.rglob("*")` visited `build/` (thousands of pytest temp trees),
    `.venv` and `.git` and discarded them afterwards, which made this audit
    take minutes on a tree that had just run the gate.
    """
    stack = [root]
    while stack:
        folder = stack.pop()
        for entry in sorted(folder.iterdir()):
            if entry.is_dir():
                if entry.name not in SKIP_DIRS:
                    stack.append(entry)
            elif entry.is_file():
                yield entry


def python_comments(path: pathlib.Path) -> list[tuple[int, str]]:
    out = []
    with path.open("rb") as handle:
        try:
            for tok in tokenize.tokenize(handle.readline):
                if tok.type == tokenize.COMMENT:
                    out.append((tok.start[0], tok.string))
        except (tokenize.TokenError, IndentationError):
            pass
    return out


def generic_comments(
    path: pathlib.Path, markers: tuple[str, ...], blocks: bool
) -> list[tuple[int, str]]:
    text = path.read_text(encoding="utf-8", errors="replace")
    out: list[tuple[int, str]] = []
    line = 1
    idx = 0
    size = len(text)
    while idx < size:
        ch = text[idx]
        if ch == "\n":
            line += 1
            idx += 1
            continue
        # string literals: skip their content
        if ch in "\"'`":
            quote = ch
            idx += 1
            while idx < size:
                if text[idx] == "\\":
                    idx += 2
                    continue
                if text[idx] == quote:
                    idx += 1
                    break
                if text[idx] == "\n":
                    line += 1
                idx += 1
            continue
        if blocks and text.startswith("/*", idx):
            start_line = line
            end = text.find("*/", idx + 2)
            end = size if end < 0 else end + 2
            chunk = text[idx:end]
            out.append((start_line, chunk))
            line += chunk.count("\n")
            idx = end
            continue
        matched = False
        for marker in markers:
            if text.startswith(marker, idx):
                end = text.find("\n", idx)
                end = size if end < 0 else end
                out.append((line, text[idx:end]))
                idx = end
                matched = True
                break
        if matched:
            continue
        idx += 1
    return out


def collect(root: pathlib.Path) -> tuple[list[tuple[str, int, str]], list[str]]:
    hits: list[tuple[str, int, str]] = []
    scanned: list[str] = []
    for path in walk(root):
        ext = path.suffix
        if ext in SYNTAX:
            spec = SYNTAX[ext]
            if spec[0] == "python":
                comments = python_comments(path)
            else:
                comments = generic_comments(path, spec[0], spec[1])
        elif path.name in HASH_NAMES:
            comments = generic_comments(path, ("#",), False)
        else:
            continue
        scanned.append(str(path.relative_to(root)))
        for lineno, text in comments:
            if HAN.search(prose(text)):
                hits.append((str(path.relative_to(root)), lineno, text.strip()))
    return hits, scanned


def outside_comments(root: pathlib.Path) -> list[tuple[str, int, str]]:
    """Lines holding Han characters that are not part of a comment."""
    leaks = []
    for path in walk(root):
        if path.suffix not in SYNTAX:
            continue
        if path.parts and "i18n" in path.parts:
            continue
        if any(part in SKIP_DIRS for part in path.parts):
            continue
        spec = SYNTAX[path.suffix]
        if spec[0] == "python":
            comment_lines = {line for line, _ in python_comments(path)}
        else:
            comment_lines = {
                line for line, _ in generic_comments(path, spec[0], spec[1])
            }
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        for lineno, text in enumerate(lines, 1):
            if lineno in comment_lines:
                continue
            if HAN.search(text):
                leaks.append((str(path.relative_to(root)), lineno, text.strip()))
    return leaks


def main() -> int:
    root = pathlib.Path(__file__).resolve().parent.parent
    verbose = "--verbose" in sys.argv
    hits, scanned = collect(root)
    print(f"scanned {len(scanned)} source files for CJK inside comments\n")
    if not hits:
        print("clean: no CJK in comments")
    else:
        for path, lineno, text in hits:
            print(f"{path}:{lineno}: {text}")
        print(f"\n{len(hits)} CJK comment(s) in {len({h[0] for h in hits})} file(s)")
    if verbose:
        leaks = outside_comments(root)
        print(f"\n--- CJK outside comments: {len(leaks)} line(s) ---")
        for path, lineno, text in leaks[:60]:
            print(f"{path}:{lineno}: {text}")
        if len(leaks) > 60:
            print(f"... and {len(leaks) - 60} more")
    return 1 if hits else 0


if __name__ == "__main__":
    raise SystemExit(main())
