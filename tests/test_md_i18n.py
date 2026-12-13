"""The translation checker must refuse the drift a reader would not notice.

A translation that loses a whole section, or that quietly stops linking to
GUIDE.md, still reads fine to anyone reading only one language, which is
everybody. Each test builds a two-document repository and asserts one rule
from docs/i18n/README.md: the fingerprint, the heading skeleton, the link
set, the switcher, and the line between "missing" and "drifted".
"""

from __future__ import annotations

import json
from pathlib import Path

from tools import md_i18n

SOURCE = """\
# Title

<!-- md-i18n-switcher: begin -->
[English](README.md) · [繁體中文](README.zh-Hant.md)
<!-- md-i18n-switcher: end -->

## Section

```sh
echo hi
```

See [GUIDE.md](GUIDE.md) and [docs/cli.md](docs/cli.md).
"""

TRANSLATION = """\
<!-- md-i18n-meta: source=README.md lang=zh-Hant sha={sha} -->
# 標題

<!-- md-i18n-switcher: begin -->
[English](README.md) · [繁體中文](README.zh-Hant.md)
<!-- md-i18n-switcher: end -->

## 章節

```sh
echo hi
```

見 [GUIDE.md](GUIDE.md) 同 [docs/cli.md](docs/cli.md)。
"""

CONFIG = {
    "source_language": "en",
    "languages": {"en": "English", "zh-Hant": "繁體中文"},
    "documents": ["README.md"],
}


def build(
    root: Path,
    *,
    source: str = SOURCE,
    translation: str | None = None,
    config: dict[str, object] | None = None,
) -> Path:
    """Write a two-document repository; the translation is omitted on request."""
    (root / "docs/i18n").mkdir(parents=True, exist_ok=True)
    (root / "docs/i18n/languages.json").write_text(
        json.dumps(config or CONFIG), encoding="utf-8"
    )
    (root / "README.md").write_text(source, encoding="utf-8")
    (root / "GUIDE.md").write_text("guide\n", encoding="utf-8")
    if translation is not None:
        (root / "README.zh-Hant.md").write_text(translation, encoding="utf-8")
    return root


def blessed(root: Path) -> Path:
    """A repository whose one translation matches its source exactly."""
    build(root)
    sha = md_i18n.fingerprint((root / "README.md").read_text(encoding="utf-8"))
    (root / "README.zh-Hant.md").write_text(
        TRANSLATION.format(sha=sha), encoding="utf-8"
    )
    return root


def messages(root: Path) -> str:
    return "\n".join(finding.message for finding in md_i18n.check(root))


def test_a_faithful_translation_passes(tmp_path: Path) -> None:
    assert md_i18n.check(blessed(tmp_path)) == []


def test_the_english_moving_makes_the_translation_stale(tmp_path: Path) -> None:
    root = blessed(tmp_path)
    (root / "README.md").write_text(
        (root / "README.md").read_text(encoding="utf-8") + "\nOne more sentence.\n",
        encoding="utf-8",
    )
    findings = md_i18n.check(root)
    assert len(findings) == 1
    assert "stale" in findings[0].message
    assert findings[0].hint.startswith("--bless")


def test_blessing_after_translating_carries_the_shrinking_a_stale_page_needs(
    tmp_path: Path,
) -> None:
    root = blessed(tmp_path)
    (root / "README.md").write_text(
        (root / "README.md").read_text(encoding="utf-8") + "\nOne more sentence.\n",
        encoding="utf-8",
    )
    md_i18n.bless("README.zh-Hant.md", root)
    assert md_i18n.check(root) == []


def test_a_lost_section_is_refused(tmp_path: Path) -> None:
    sha = md_i18n.fingerprint(SOURCE)
    root = build(
        tmp_path, translation=TRANSLATION.format(sha=sha).replace("## 章節\n", "")
    )
    assert "heading skeleton differs" in messages(root)


def test_a_lost_code_block_is_refused(tmp_path: Path) -> None:
    sha = md_i18n.fingerprint(SOURCE)
    root = build(
        tmp_path,
        translation=TRANSLATION.format(sha=sha).replace("```sh\necho hi\n```\n", ""),
    )
    assert "fenced code blocks differ" in messages(root)


def test_a_lost_link_is_refused(tmp_path: Path) -> None:
    sha = md_i18n.fingerprint(SOURCE)
    root = build(
        tmp_path, translation=TRANSLATION.format(sha=sha).replace("(GUIDE.md)", "")
    )
    assert "links the source has and this page lost: GUIDE.md" in messages(root)


def test_an_invented_link_is_refused(tmp_path: Path) -> None:
    sha = md_i18n.fingerprint(SOURCE)
    text = TRANSLATION.format(sha=sha).replace(
        "同 [docs/cli.md](docs/cli.md)",
        "同 [docs/cli.md](docs/cli.md) 及 [SECURITY.md](SECURITY.md)",
    )
    root = build(tmp_path, translation=text)
    assert "links this page has and the source does not: SECURITY.md" in messages(root)


def test_the_switcher_must_list_the_languages_that_exist(tmp_path: Path) -> None:
    root = blessed(tmp_path)
    (root / "README.md").write_text(
        SOURCE.replace("· [繁體中文](README.zh-Hant.md)", "· [日本語](README.ja.md)"),
        encoding="utf-8",
    )
    assert "switcher is missing or does not list the languages that exist" in messages(
        root
    )
    files = md_i18n.write_switchers(root)
    # The translation already listed exactly what exists; only the source moved.
    assert files == ["README.md"]
    assert md_i18n.check(root) == []


def test_a_missing_translation_is_coverage_not_a_defect(tmp_path: Path) -> None:
    root = build(
        tmp_path, source=SOURCE.replace(" · [繁體中文](README.zh-Hant.md)", "")
    )
    assert md_i18n.check(root) == []
    assert "missing" in md_i18n.report(root)


def test_report_separates_ok_from_stale(tmp_path: Path) -> None:
    root = blessed(tmp_path)
    assert "zh-Hant  ok" in md_i18n.report(root)
    (root / "README.md").write_text(SOURCE + "\nExtra.\n", encoding="utf-8")
    assert "zh-Hant  stale" in md_i18n.report(root)


def test_blessing_infers_the_source_when_the_meta_line_is_absent(
    tmp_path: Path,
) -> None:
    root = build(tmp_path, translation=TRANSLATION.format(sha="000000000000"))
    line = md_i18n.bless("README.zh-Hant.md", root)
    assert line.startswith("<!-- md-i18n-meta: source=README.md lang=zh-Hant sha=")
    assert md_i18n.check(root) == []


def test_the_repository_itself_is_green() -> None:
    assert md_i18n.check(md_i18n.ROOT) == [], (
        "a shipped translation drifted from its source"
    )
