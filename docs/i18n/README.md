# Translating the Markdown

`README.md` and `CONTRIBUTING.md` are written in English and translated beside
themselves, one file per language, named for its tag:

```
README.md            README.zh-Hant.md   README.zh-Hans.md   README.ja.md
CONTRIBUTING.md      CONTRIBUTING.zh-Hant.md
```

Siblings, not a `docs/i18n/zh-Hant/` tree, because a translation then keeps the
source's relative links verbatim — `[GUIDE.md](GUIDE.md)` stays `GUIDE.md` — and
the checker can require the two pages to link to exactly the same set of files.
A translation that points somewhere the English does not is refused, not
reviewed.

## The two lines a translation carries

Every translated file opens with a fingerprint:

```markdown
<!-- md-i18n-meta: source=README.md lang=zh-Hant sha=06c569e8dc53 -->
```

`sha` is the first twelve hex digits of the source's bytes, newline-normalised.
If the English moves, the fingerprint stops matching and `make md-i18n-check`
says "stale" with the fix: read the new English, update the translation, then
`--bless` it. That command rewrites one line and nothing else, so blessing is
the human's statement "this text is the translation of the current source", not
a machine's guess.

Under the first heading sits a switcher listing the languages whose files
actually exist:

```markdown
<!-- md-i18n-switcher: begin -->
[English](README.md) · [繁體中文](README.zh-Hant.md) · [日本語](README.ja.md)
<!-- md-i18n-switcher: end -->
```

`python tools/md_i18n.py --switcher` regenerates it everywhere; the marker
comments mean the block is found by machine, not by line number.

## Commands

```
python tools/md_i18n.py --check      # the gate: stale, wrong shape, wrong links
python tools/md_i18n.py --report     # coverage: ok, stale, missing, per document
python tools/md_i18n.py --switcher   # rewrite every switcher block
python tools/md_i18n.py --bless README.ja.md
```

`make md-i18n-check` runs `--check`, and `make check` includes it.

## What the check proves, and what it does not

It proves the fingerprint matches, the heading skeleton (levels, in order) and
the fenced-code count match, the link targets are the same set, and the
switcher lists exactly the languages that exist.

It does not prove the prose is good. Nobody's tool can, and a checker that
claimed to would be the same kind of lie this project refuses elsewhere: it
would let a page say "日本語訳" above text that is three sentences of English.

A missing translation is coverage, not a defect — `--report` counts it, the
gate stays quiet — so a language can land one document at a time. A translation
that exists but drifted fails, because silence there is how a language list
ends up promising pages nobody wrote.

## Adding a language

1. Add `tag: Display name` to `docs/i18n/languages.json` (`zh-Hant`, `zh-Hans`,
   `ja` are there; the error-message catalogs in `i18n/` use the same tags).
2. Copy the source page to `<stem>.<tag>.md`, translate the prose, keep every
   heading, code block and link.
3. `python tools/md_i18n.py --switcher` then
   `python tools/md_i18n.py --bless <file>`.
4. `make md-i18n-check`.

## Current coverage

```
python tools/md_i18n.py --report
```

`README.md` is translated into 繁體中文, 简体中文 and 日本語; `CONTRIBUTING.md`
into 繁體中文. The rest are English only and stay that way until someone
translates them — this file does not list languages that have no page.

The error-message catalogs under `i18n/` are a separate system
(`tools/extract_i18n.py`, `polyglot --lang`); translating a message is not the
same job as translating a page, and this tool never touches those files.
