"""Keep the Homebrew formula pinned to the version the repository ships.

A formula carries three version facts — the source `url`, the archive
`sha256`, and the `version` line the formula adds when the tag alone is not
enough — and all three drift the moment a release tag moves. This rewrites
them in one step, and `--check` reports a stale formula for CI without
writing anything.

The sha256 is taken from `--sha256` when given, from a local `--archive`, or
by downloading the release tarball, in that order; nothing is fetched when the
formula already matches.

    python tools/update_homebrew.py --version 0.5.0 --archive dist/polyglot.tar.gz
    python tools/update_homebrew.py --check
"""

from __future__ import annotations

import argparse
import hashlib
import re
import sys
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path

REPO = "Tony123-tech/Polyglot-lang"
FORMULA = Path("packaging/homebrew/polyglot.rb")
PYPROJECT = Path("pyproject.toml")

_URL = re.compile(r'^(\s*)url\s+"([^"]*)"\s*$', re.MULTILINE)
_SHA = re.compile(r'^(\s*)sha256\s+"([^"]*)"\s*$', re.MULTILINE)
_VERSION = re.compile(r'^(\s*)version\s+"([^"]*)"\s*$', re.MULTILINE)


def project_version(text: str) -> str:
    """The `version` line under `[project]`, which is the repo's own answer."""
    match = re.search(
        r'^\[project\][^\[]*?^version\s*=\s*"([^"]+)"', text, re.MULTILINE | re.DOTALL
    )
    if match is None:
        raise SystemExit("update_homebrew: pyproject.toml has no [project] version")
    return match.group(1)


def release_url(version: str, repo: str = REPO) -> str:
    """The GitHub tag tarball a formula points at."""
    return f"https://github.com/{repo}/archive/refs/tags/v{version}.tar.gz"


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def archive_sha256(url: str) -> str:
    """Download a URL just far enough to hash it."""
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme != "https" or parsed.netloc != "github.com":
        raise SystemExit(
            "update_homebrew: archive URL must be an https://github.com URL"
        )
    with tempfile.TemporaryDirectory() as scratch:
        target = Path(scratch) / "archive"
        with urllib.request.urlopen(url) as response, target.open("wb") as handle:
            for chunk in iter(lambda: response.read(1 << 20), b""):
                handle.write(chunk)
        return file_sha256(target)


def current(formula: str) -> tuple[str, str, str]:
    """The `(url, sha256, version)` a formula currently declares."""

    def grab(pattern: re.Pattern[str]) -> str:
        match = pattern.search(formula)
        return match.group(2) if match else ""

    return grab(_URL), grab(_SHA), grab(_VERSION)


def rewrite(formula: str, url: str, sha: str, version: str) -> str:
    """Point a formula's three version facts at one release."""
    for keyword, pattern, value in (
        ("url", _URL, url),
        ("sha256", _SHA, sha),
        ("version", _VERSION, version),
    ):
        if not pattern.search(formula):
            raise SystemExit(f"update_homebrew: the formula has no `{keyword}` line")
        formula = pattern.sub(
            lambda match, keyword=keyword, value=value: (
                f'{match.group(1)}{keyword} "{value}"'
            ),
            formula,
            count=1,
        )
    return formula


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--formula", type=Path, default=FORMULA)
    parser.add_argument("--version", default="")
    parser.add_argument("--repo", default=REPO)
    parser.add_argument("--url", default="")
    parser.add_argument("--sha256", default="")
    parser.add_argument("--archive", type=Path)
    parser.add_argument(
        "--check",
        action="store_true",
        help="report a stale formula and exit 1, without writing",
    )
    args = parser.parse_args(argv)

    formula_path: Path = args.formula
    if not formula_path.is_file():
        print(f"update_homebrew: no formula at {formula_path}", file=sys.stderr)
        return 2
    text = formula_path.read_text()
    version = args.version or project_version(PYPROJECT.read_text())
    url = args.url or release_url(version, args.repo)

    declared = current(text)
    if args.sha256:
        digest = args.sha256
    elif args.archive is not None:
        digest = file_sha256(args.archive)
    elif declared[0] == url and declared[1]:
        # Same release, already hashed: a check must not need the network.
        digest = declared[1]
    elif args.check:
        digest = declared[1]
    else:
        digest = archive_sha256(url)

    updated = rewrite(text, url, digest, version)
    if updated == text:
        print(f"update_homebrew: {formula_path} already at {version}")
        return 0
    if args.check:
        print(
            f"update_homebrew: {formula_path} is stale "
            f"(have {declared[2] or 'no version'}, want {version})",
            file=sys.stderr,
        )
        return 1
    formula_path.write_text(updated)
    print(f"update_homebrew: {formula_path} pinned to {version} ({digest[:12]})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
