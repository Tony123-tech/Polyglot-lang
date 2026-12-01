"""Batch 30: lint/doc attributes survive the round trip into Rust source."""

from __future__ import annotations

from backends.rust.codegen import RustCodegen
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _rust(source: str) -> str:
    return RustCodegen().generate(parse(lex(source)))


def test_bare_deprecated_and_doc_are_emitted() -> None:
    code = _rust(
        "#[deprecated]\n#[doc(hidden)]\nfn f() -> i64 { 1 }\nfn main() -> i64 { f() }\n"
    )
    assert "#[deprecated]" in code
    assert "#[doc(hidden)]" in code


def test_deprecated_note_keeps_its_quotes() -> None:
    code = _rust(
        '#[deprecated(note = "use g")]\nfn f() -> i64 { 1 }\nfn main() -> i64 { 1 }\n'
    )
    assert '#[deprecated(note="use g")]' in code


def test_must_use_message_is_keyed_not_parenthesised() -> None:
    code = _rust(
        '#[must_use = "check it"]\nfn f() -> i64 { 1 }\nfn main() -> i64 { 1 }\n'
    )
    assert '#[must_use = "check it"]' in code


def test_allow_keeps_its_argument_list() -> None:
    code = _rust(
        "#[allow(unused_variables)]\nfn f() -> i64 { 1 }\nfn main() -> i64 { 1 }\n"
    )
    assert "#[allow(unused_variables)]" in code


def test_doc_alias_is_ignored_rather_than_misrendered() -> None:
    code = _rust('#[doc(alias = "g")]\nfn f() -> i64 { 1 }\nfn main() -> i64 { 1 }\n')
    assert 'doc(alias="g")' in code
