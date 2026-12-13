"""Keep translated Markdown beside its source, and prove the two still match.

A translation sits next to the file it mirrors, named for its tag: `README.md`
gains `README.zh-Hant.md`, `README.zh-Hans.md` and `README.ja.md`. Siblings keep
the source's relative links verbatim, so a translation cannot quietly point the
reader somewhere else or link to a page it invented.

Each translation opens with one machine-readable line and a switcher block:

    <!-- md-i18n-meta: source=README.md lang=zh-Hant sha=4c1f7b2d90ae -->
    <!-- md-i18n-switcher: begin -->
    [English](README.md) · [繁體中文](README.zh-Hant.md) · [日本語](README.ja.md)
    <!-- md-i18n-switcher: end -->

`--check` proves three things: the fingerprint matches the source's current
bytes (otherwise the English moved and the translation is stale), the heading
skeleton and the set of link targets equal the source's, and the switcher lists
exactly the languages whose files exist. It does not pretend to prove the prose
is a good translation — a human reads it and then `--bless` records the new
fingerprint, which is the statement "this text is now the translation".

A missing translation is coverage, not a defect: `--report` counts it and the
gate stays quiet. A present one that drifted fails, because silence there is
how a repository ends up with a language list that promises pages nobody wrote.

Usage:
    python tools/md_i18n.py --check
    python tools/md_i18n.py --report
    python tools/md_i18n.py --switcher             # rewrite every switcher
    python tools/md_i18n.py --bless README.ja.md    # after editing a translation
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = Path("docs/i18n/languages.json")

META_RE = re.compile(r"<!-- md-i18n-meta: (?P<body>.*?) -->")
FIELD_RE = re.compile(r"(?P<key>[a-z]+)=(?P<value>[^\s]+)")
SWITCHER_BEGIN = "<!-- md-i18n-switcher: begin -->"
SWITCHER_END = "<!-- md-i18n-switcher: end -->"
SWITCHER_RE = re.compile(
    re.escape(SWITCHER_BEGIN) + r"\n(?P<body>.*?)\n" + re.escape(SWITCHER_END),
    re.DOTALL,
)
HEADING_RE = re.compile(r"^(?P<level>#{1,6}) ", re.MULTILINE)
FENCE_RE = re.compile(r"^```", re.MULTILINE)
LINK_RE = re.compile(r"\]\((?P<target>[^()\s]+)")
TAG_RE = re.compile(r"^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$")


@dataclass(frozen=True)
class Config:
    """The languages a document may be translated into, and which documents."""

    source_language: str
    languages: dict[str, str]
    documents: tuple[str, ...]

    def translations_of(self, document: str) -> list[tuple[str, str]]:
        """Return (tag, display name) for every target language, in order."""
        return [
            (tag, name)
            for tag, name in self.languages.items()
            if tag != self.source_language
        ]


@dataclass(frozen=True)
class Finding:
    """One reason the gate refuses, with the command that fixes it."""

    path: str
    message: str
    hint: str = ""


def load_config(root: Path = ROOT) -> Config:
    raw = json.loads((root / CONFIG_PATH).read_text(encoding="utf-8"))
    languages = raw["languages"]
    source = raw["source_language"]
    if source not in languages:
        raise ValueError(f"source_language {source!r} is not in languages")
    for tag in languages:
        if not TAG_RE.match(tag):
            raise ValueError(f"not a language tag: {tag!r}")
    return Config(
        source_language=source,
        languages={str(tag): str(name) for tag, name in languages.items()},
        documents=tuple(str(doc) for doc in raw["documents"]),
    )


def fingerprint(text: str) -> str:
    """Twelve hex digits over the bytes a reader would see, newline-normalised.

    The length is short enough to sit in a comment and long enough that an
    accidental match after an edit is not a real possibility.
    """
    normalised = text.replace("\r\n", "\n")
    return hashlib.sha1(normalised.encode("utf-8")).hexdigest()[:12]


def translation_of(document: str, tag: str) -> str:
    """`README.md` + `zh-Hant` -> `README.zh-Hant.md`, in the same directory."""
    path = Path(document)
    return str(path.with_name(f"{path.stem}.{tag}.md"))


def strip_switcher(text: str) -> str:
    return SWITCHER_RE.sub("", text)


def skeleton(text: str) -> tuple[tuple[int, ...], int, tuple[str, ...]]:
    """Heading levels, fenced-block count and link targets, switcher excluded.

    Heading text is free — that is what translating means. The shape is not:
    a translation that drops a section or a code block is a different document,
    and the reader of the English page cannot tell from the switcher.
    """
    body = strip_switcher(text)
    levels = tuple(len(match.group("level")) for match in HEADING_RE.finditer(body))
    fences = len(FENCE_RE.findall(body))
    links = tuple(sorted(match.group("target") for match in LINK_RE.finditer(body)))
    return levels, fences, links


def read_meta(text: str) -> dict[str, str] | None:
    match = META_RE.search(text)
    if match is None:
        return None
    return {
        m.group("key"): m.group("value") for m in FIELD_RE.finditer(match.group("body"))
    }


def meta_line(source: str, lang: str, sha: str) -> str:
    return f"<!-- md-i18n-meta: source={source} lang={lang} sha={sha} -->"


def expected_switcher(config: Config, document: str, root: Path = ROOT) -> str:
    """Links for exactly the languages whose file exists, source first."""
    entries: list[str] = []
    for tag, name in config.languages.items():
        path = (
            document if tag == config.source_language else translation_of(document, tag)
        )
        if (root / path).exists():
            entries.append(f"[{name}]({Path(path).name})")
    body = " · ".join(entries)
    return f"{SWITCHER_BEGIN}\n{body}\n{SWITCHER_END}"


def place_switcher(text: str, block: str) -> str:
    """Replace the block in place, or put it under the first heading."""
    if SWITCHER_RE.search(text):
        return SWITCHER_RE.sub(lambda _: block, text, count=1)
    lines = text.split("\n")
    for index, line in enumerate(lines):
        if HEADING_RE.match(line):
            lines[index + 1 : index + 1] = ["", block]
            return "\n".join(lines)
    return block + "\n\n" + text


def _skeleton_findings(relative: str, source_text: str, text: str) -> list[Finding]:
    findings: list[Finding] = []
    source_shape = skeleton(source_text)
    shape = skeleton(text)
    if shape[0] != source_shape[0]:
        detail = f"{len(shape[0])} headings"
        if len(shape[0]) == len(source_shape[0]):
            detail += f" at levels {list(shape[0])} instead of {list(source_shape[0])}"
        findings.append(
            Finding(
                relative,
                f"heading skeleton differs: source has {len(source_shape[0])}, "
                f"translation has {detail}",
            )
        )
    if shape[1] != source_shape[1]:
        findings.append(
            Finding(
                relative,
                f"fenced code blocks differ: source has {source_shape[1]}, "
                f"translation has {shape[1]}",
            )
        )
    missing = sorted(set(source_shape[2]) - set(shape[2]))
    extra = sorted(set(shape[2]) - set(source_shape[2]))
    if missing:
        findings.append(
            Finding(
                relative,
                "links the source has and this page lost: " + ", ".join(missing),
            )
        )
    if extra:
        findings.append(
            Finding(
                relative,
                "links this page has and the source does not: " + ", ".join(extra),
            )
        )
    return findings


def check(root: Path = ROOT) -> list[Finding]:
    """Every finding that stops `make md-i18n-check`; empty means green."""
    config = load_config(root)
    findings: list[Finding] = []
    for document in config.documents:
        source_path = root / document
        if not source_path.exists():
            findings.append(
                Finding(document, "document listed in languages.json is missing")
            )
            continue
        source_text = source_path.read_text(encoding="utf-8")
        want = expected_switcher(config, document, root)
        found = SWITCHER_RE.search(source_text)
        if found is None or found.group(0) != want:
            findings.append(
                Finding(
                    document,
                    "switcher is missing or does not list the languages that exist",
                    "python tools/md_i18n.py --switcher",
                )
            )
        sha = fingerprint(source_text)
        for tag, _ in config.translations_of(document):
            relative = translation_of(document, tag)
            path = root / relative
            if not path.exists():
                continue
            text = path.read_text(encoding="utf-8")
            meta = read_meta(text)
            if meta is None:
                findings.append(
                    Finding(relative, "no md-i18n-meta line", "--bless " + relative)
                )
            else:
                if meta.get("source") != document:
                    findings.append(
                        Finding(
                            relative,
                            f"meta says source={meta.get('source')} but this page mirrors "
                            f"{document}",
                        )
                    )
                if meta.get("lang") != tag:
                    findings.append(
                        Finding(
                            relative,
                            f"meta says lang={meta.get('lang')}, expected {tag}",
                        )
                    )
                if meta.get("sha") != sha:
                    findings.append(
                        Finding(
                            relative,
                            "stale: the English moved after this translation was blessed",
                            "--bless " + relative + " (after reading the new text)",
                        )
                    )
            findings.extend(_skeleton_findings(relative, source_text, text))
            if (
                SWITCHER_RE.search(text) is None
                or SWITCHER_RE.search(text).group(0) != want
            ):
                findings.append(
                    Finding(
                        relative,
                        "switcher is missing or does not list the languages that exist",
                        "python tools/md_i18n.py --switcher",
                    )
                )
    return findings


def report(root: Path = ROOT) -> str:
    """One line per document and language: source, ok, stale or missing."""
    config = load_config(root)
    lines: list[str] = []
    for document in config.documents:
        source_path = root / document
        sha = (
            fingerprint(source_path.read_text(encoding="utf-8"))
            if source_path.exists()
            else ""
        )
        lines.append(f"{document}")
        for tag, name in config.languages.items():
            if tag == config.source_language:
                lines.append(f"  {tag:<8} source")
                continue
            relative = translation_of(document, tag)
            path = root / relative
            if not path.exists():
                lines.append(f"  {tag:<8} missing  ({name})")
                continue
            meta = read_meta(path.read_text(encoding="utf-8")) or {}
            state = "ok" if meta.get("sha") == sha else "stale"
            lines.append(f"  {tag:<8} {state:<6} {relative}")
    return "\n".join(lines)


def write_switchers(root: Path = ROOT) -> list[str]:
    """Rewrite every switcher block; returns the files touched."""
    config = load_config(root)
    touched: list[str] = []
    for document in config.documents:
        for tag in config.languages:
            relative = (
                document
                if tag == config.source_language
                else translation_of(document, tag)
            )
            path = root / relative
            if not path.exists():
                continue
            text = path.read_text(encoding="utf-8")
            block = expected_switcher(config, document, root)
            updated = place_switcher(text, block)
            if updated != text:
                path.write_text(updated, encoding="utf-8")
                touched.append(relative)
    return touched


def bless(relative: str, root: Path = ROOT) -> str:
    """Record the current source fingerprint in one translation's meta line.

    This is the human saying "I read the new English and this text is the
    translation of it". It rewrites exactly one line and nothing else.
    """
    path = root / relative
    if not path.exists():
        raise SystemExit(f"md-i18n: no such file: {relative}")
    text = path.read_text(encoding="utf-8")
    meta = read_meta(text)
    if meta is None:
        stem = Path(relative).stem
        source, _, lang = stem.partition(".")
        if not lang:
            raise SystemExit(
                f"md-i18n: cannot infer lang from {relative}; add a meta line"
            )
        meta = {"source": f"{source}.md", "lang": lang}
    source_path = root / meta["source"]
    if not source_path.exists():
        raise SystemExit(
            f"md-i18n: {relative} mirrors {meta['source']}, which is missing"
        )
    line = meta_line(
        meta["source"],
        meta["lang"],
        fingerprint(source_path.read_text(encoding="utf-8")),
    )
    if META_RE.search(text) is None:
        text = line + "\n" + text
    else:
        text = META_RE.sub(lambda _: line, text, count=1)
    path.write_text(text, encoding="utf-8")
    return line


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Check translated Markdown against its source."
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--check", action="store_true", help="fail on any drift")
    group.add_argument(
        "--report", action="store_true", help="print coverage and staleness"
    )
    group.add_argument(
        "--switcher", action="store_true", help="rewrite switcher blocks"
    )
    group.add_argument(
        "--bless", metavar="FILE", nargs="+", help="record a translation as read"
    )
    parser.add_argument("--root", type=Path, default=ROOT, help="repository root")
    args = parser.parse_args(argv)

    if args.report:
        print(report(args.root))
        return 0
    if args.switcher:
        touched = write_switchers(args.root)
        for relative in touched:
            print(f"switcher: {relative}")
        print(f"switcher: {len(touched)} file(s) rewritten")
        return 0
    if args.bless:
        for relative in args.bless:
            print(f"blessed: {bless(relative, args.root)}")
        return 0

    findings = check(args.root)
    for finding in findings:
        print(f"{finding.path}: {finding.message}")
        if finding.hint:
            print(f"  {finding.hint}")
    if findings:
        print(f"md-i18n: {len(findings)} finding(s)")
        return 1
    config = load_config(args.root)
    documents = len(config.documents)
    translations = sum(
        1
        for document in config.documents
        for tag, _ in config.translations_of(document)
        if (args.root / translation_of(document, tag)).exists()
    )
    print(f"md-i18n: {documents} document(s), {translations} translation(s) hold")
    return 0


if __name__ == "__main__":
    sys.exit(main())
