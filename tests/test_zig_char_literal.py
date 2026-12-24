"""Zig emission of character literals, and the keyword rule around identifiers.

A character literal reaches Zig through `_quote_char`. The case that matters is
the backslash: `'\\'` written verbatim opens an escape the Zig lexer never
closes, so the whole unit fails to build. These tests pin the emission without
needing a Zig toolchain.
"""

from __future__ import annotations

from zig.backend import _quote_char


def test_a_plain_character_is_emitted_as_itself():
    assert _quote_char("a") == "'a'"


def test_a_backslash_is_escaped():
    assert _quote_char("\\") == "'\\\\'"


def test_a_quote_is_escaped():
    assert _quote_char("'") == "'\\''"


def test_the_named_controls_are_escaped():
    assert _quote_char("\n") == "'\\n'"
    assert _quote_char("\r") == "'\\r'"
    assert _quote_char("\t") == "'\\t'"


def test_a_nul_byte_becomes_a_hex_escape():
    assert _quote_char("\0") == "'\\x00'"
