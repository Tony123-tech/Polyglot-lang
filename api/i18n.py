"""Message catalogs for `--lang` (item 38).

The catalogs live in ``i18n/*.yaml`` as flat, JSON-quoted key/value pairs. That
is valid YAML for any parser, and it is also readable by this module without
PyYAML: the runtime dependency list has no YAML library and adding one to
translate nine error codes would be a poor trade.

What the catalog covers: the `explain` metadata (title, meaning, tip), the
plain-language paragraph per code, and the frame `api.diag_lang` puts around a
printed diagnostic block. The compiler's sentence inside that block is still
assembled from live values (types, spans, path names) at the raise site, so it
is printed verbatim rather than translated.

English is the default because it is the language most readers of a young
compiler already have; every other catalog is one flag away.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

CATALOG_DIR = Path(__file__).resolve().parent.parent / "i18n"

#: Catalog served when no flag or environment override names one.
DEFAULT_LANG = "en"
#: Environment override, checked after ``--lang`` and before the default.
ENV_VAR = "POLYGLOT_LANG"

#: Input spellings accepted on the command line, mapped to catalog stems.
ALIASES = {
    "en-us": "en",
    "en-gb": "en",
    "english": "en",
    "zh": "zh-Hant",
    "zh-tw": "zh-Hant",
    "zh-hk": "zh-Hant",
    "zh-hant-tw": "zh-Hant",
    "zhtw": "zh-Hant",
    "tc": "zh-Hant",
    "traditional": "zh-Hant",
    "繁體": "zh-Hant",
    "繁體中文": "zh-Hant",
    "zh-cn": "zh-Hans",
    "zh-sg": "zh-Hans",
    "zh-hans-cn": "zh-Hans",
    "zhcn": "zh-Hans",
    "sc": "zh-Hans",
    "simplified": "zh-Hans",
    "简体": "zh-Hans",
    "简体中文": "zh-Hans",
    "cantonese": "yue",
    "yue-hk": "yue",
    "粵語": "yue",
    "廣東話": "yue",
    "hi-in": "hi",
    "hindi": "hi",
    "हिन्दी": "hi",
    "es-es": "es",
    "es-419": "es",
    "es-mx": "es",
    "spanish": "es",
    "español": "es",
    "ru-ru": "ru",
    "russian": "ru",
    "русский": "ru",
    "ja-jp": "ja",
    "jp": "ja",
    "japanese": "ja",
    "日本語": "ja",
}

#: Labels printed around an explainer. Translated with the catalog when it has
#: the key; the English text below is what `i18n/en.yaml` carries.
LABELS = {
    "codes": "Polyglot error codes:",
    "hint": "Run `polyglot explain E001` for a wrong/right example.",
    "meaning": "Meaning:",
    "wrong": "Wrong:",
    "fixed": "Fixed:",
    "tip": "Tip:",
    "partial": "Translated prose; the code samples and inline compiler messages stay English.",
    "no_plain": (
        "plain: no plain-language text exists for this message yet. The technical "
        "block above is the complete description; the code list is in `polyglot explain`."
    ),
}


class I18nError(Exception):
    """An unknown language, or a catalog that cannot be read."""


def _parse_catalog(text: str, path: Path) -> dict[str, str]:
    entries: dict[str, str] = {}
    meta: dict[str, str] = {}
    in_messages = False
    for raw in text.splitlines():
        line = raw.rstrip()
        if not line or line.lstrip().startswith("#"):
            continue
        if not line.startswith(" ") and line.endswith(":"):
            in_messages = line.strip() == "messages:"
            continue
        if not in_messages:
            if ":" in line:
                key, value = line.split(":", 1)
                meta[key.strip()] = value.strip()
            continue
        stripped = line.strip()
        if not stripped.startswith('"'):
            raise I18nError(
                f"{path.name}: expected a quoted key, got {stripped[:40]!r}"
            )
        key_text, _, rest = stripped.partition(":")
        try:
            key = json.loads(key_text)
            value = json.loads(rest.strip())
        except json.JSONDecodeError as error:
            raise I18nError(f"{path.name}: {error}") from None
        entries[key] = value
    entries.setdefault("lang", meta.get("lang", path.stem))
    entries.setdefault("name", meta.get("name", path.stem))
    return entries


#: System locales that select a catalog when nothing else names one.
LOCALE_ALIASES = {
    "zh_tw": "zh-Hant",
    "zh_hk": "zh-Hant",
    "zh_hant": "zh-Hant",
    "zh_cn": "zh-Hans",
    "zh_sg": "zh-Hans",
    "zh_hans": "zh-Hans",
    "ja_jp": "ja",
    "ja": "ja",
}


def locale_lang() -> str | None:
    """Catalog named by the system locale, or ``None`` when it is unspecified."""
    for name in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = os.environ.get(name, "").strip()
        if not value:
            continue
        base = value.split(".", 1)[0].split("@", 1)[0].replace("-", "_").lower()
        if base in LOCALE_ALIASES:
            return LOCALE_ALIASES[base]
        return None
    return None


def project_lang(root: Path | None = None) -> str | None:
    """Catalog named by ``lang = "..."`` in the project's ``polyglot.toml``."""
    try:
        from _compat import toml as tomllib
    except ImportError:  # pragma: no cover - tomli is a declared dependency
        return None
    manifest = Path(root or Path.cwd()) / "polyglot.toml"
    try:
        data = tomllib.loads(manifest.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    value = data.get("lang")
    if value is None:
        project = data.get("project")
        if isinstance(project, dict):
            value = project.get("lang")
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def default_lang() -> str:
    """Catalog used when the flag names none: env, project, locale, English."""
    env = os.environ.get(ENV_VAR, "").strip()
    if env:
        return env
    from_project = project_lang()
    if from_project:
        return from_project
    from_locale = locale_lang()
    if from_locale:
        return from_locale
    return DEFAULT_LANG


def resolve_lang(requested: str | None) -> str:
    """Flag, then ``POLYGLOT_LANG``, project ``polyglot.toml``, locale, English.

    Unknown spellings raise :class:`I18nError` naming the catalogs that exist,
    so the caller can turn that into exit 2 instead of silently falling back.
    """
    pick = (requested or "").strip()
    if not pick or pick.lower() == "auto":
        from_locale = locale_lang()
        if pick.lower() == "auto" and from_locale:
            pick = from_locale
        else:
            pick = default_lang()
            if pick.lower() == "auto":
                pick = from_locale or DEFAULT_LANG
    pick = ALIASES.get(pick.lower(), pick)
    load(pick)
    return pick


def is_english(lang: str | None) -> bool:
    """True when no translation is wanted (the catalog mirrors the source)."""
    return lang in (None, "", "en")


def label(lang: str | None, key: str) -> str:
    """The printed label around an explainer, translated when available."""
    return message(lang, f"label.{key}", LABELS[key])


def available() -> dict[str, str]:
    """Language code to display name, read from the catalog headers."""
    out: dict[str, str] = {}
    for path in sorted(CATALOG_DIR.glob("*.yaml")):
        text = path.read_text(encoding="utf-8")
        header: dict[str, str] = {}
        for line in text.splitlines():
            if line.startswith(("lang:", "name:")):
                key, value = line.split(":", 1)
                header[key] = value.strip()
        out[header.get("lang", path.stem)] = header.get("name", path.stem)
    return out


def load(lang: str) -> dict[str, str]:
    path = CATALOG_DIR / f"{lang}.yaml"
    if not path.exists():
        known = ", ".join(sorted(available()))
        raise I18nError(f"unknown language {lang!r}; available: {known}")
    return _parse_catalog(path.read_text(encoding="utf-8"), path)


def message(lang: str | None, key: str, default: str = "") -> str:
    """Return the translated string, falling back to ``default``."""
    if is_english(lang) or lang is None:
        return default
    return load(lang).get(key, default)


def translated_explainer(
    lang: str | None, code: str, entry: dict[str, str]
) -> dict[str, str]:
    """Return an explainer with translated prose and unchanged code samples."""
    if is_english(lang) or lang is None:
        return entry
    catalog = load(lang)
    out: dict[str, str] = {str(k): str(v) for k, v in entry.items()}
    for field, prefix in (("title", "title"), ("meaning", "meaning"), ("tip", "tip")):
        out[field] = catalog.get(f"code.{code}.{prefix}", entry[field])
    return out


def plain(code: str, lang: str | None, default: str) -> str:
    if is_english(lang) or lang is None:
        return default
    return message(lang, f"plain.{code}", default)
