"""The diagnostic contract, enforced for both the text and the JSON form.

`docs/diagnostic-spec.md` is the written shape; this file is the executable
half. A literal of one scalar family assigned to an annotation of another used
to reach the backend's runtime cast and fail there as a bare Python TypeError
with no code and no location, so every case below pins the E001 that replaced
it, plus the five-line block the CLI prints and the JSON fields the editor
reads.
"""

from __future__ import annotations

import json

import pytest

from api.cli import _error_payload, _format_five_line_english
from backends import get_backend
from backends.errors import LiteralTypeError
from compiler.core.lexer import lex
from compiler.core.parser import parse

# (name, source, expected literal text inside the span)
MISMATCHES = [
    (
        "string into i64",
        'fn main() -> i64 {\n    let x: i64 = "text";\n    x\n}',
        '"text"',
    ),
    ("bool into i64", "fn main() -> i64 {\n    let x: i64 = true;\n    x\n}", "true"),
    ("char into i64", "fn main() -> i64 {\n    let x: i64 = 'a';\n    x\n}", "'a'"),
    ("string into f64", 'fn main() -> f64 {\n    let x: f64 = "pi";\n    x\n}', '"pi"'),
]

# Sources that look like a boundary but are legal: an integer literal adapts to
# the annotation, and a string literal into String is the same family.
LEGAL = [
    (
        "integer into usize",
        "fn main() -> i64 {\n    let n: usize = 5;\n    n as i64\n}",
    ),
    ("string into String", 'fn main() -> i64 {\n    let s: String = "x";\n    0\n}'),
    ("bool into bool", "fn main() -> i64 {\n    let b: bool = true;\n    0\n}"),
]


def _compile(source: str):
    return get_backend("python", trusted=True).compile(parse(lex(source)))


def _literal_error(source: str) -> LiteralTypeError:
    with pytest.raises(LiteralTypeError) as caught:
        _compile(source)
    return caught.value


@pytest.mark.parametrize(("name", "source", "literal"), MISMATCHES)
def test_a_literal_of_the_wrong_family_is_e001_at_the_annotation(
    name: str, source: str, literal: str
) -> None:
    error = _literal_error(source)
    assert error.code == "E001"
    assert 0 < error.line <= len(source.splitlines())
    assert error.col > 0
    assert error.span is not None
    start, end = error.span
    assert source[start:end] == literal


@pytest.mark.parametrize(("name", "source"), LEGAL)
def test_an_adapting_literal_is_not_a_boundary_error(name: str, source: str) -> None:
    _compile(source)  # must not raise


def test_the_text_form_is_five_lines_in_a_fixed_order() -> None:
    error = _literal_error(MISMATCHES[0][1])
    lines = _format_five_line_english(error).splitlines()
    assert lines[0].startswith("error[E001]: ")
    assert lines[1].startswith("  reason: ")
    assert lines[2].startswith("  help: ")
    assert lines[3].startswith("  note: ")
    assert lines[4].startswith("  at: line ")
    assert ", column " in lines[4]


def test_the_text_form_never_names_a_python_exception_class() -> None:
    error = _literal_error(MISMATCHES[0][1])
    block = _format_five_line_english(error)
    assert "TypeError" not in block
    assert "ord(" not in block


def test_the_json_form_carries_the_same_fact_as_the_text_form() -> None:
    source = MISMATCHES[0][1]
    error = _literal_error(source)
    payload = json.loads(json.dumps(_error_payload(error, source)))
    assert payload["code"] == "E001"
    assert payload["line"] == error.line
    assert payload["col"] == error.col
    assert payload["span"] == list(error.span)
    assert payload["message"].startswith("type mismatch: found String, expected i64")
    assert "error[" not in payload["message"]


def test_a_literal_error_fix_hint_does_not_suggest_a_cast() -> None:
    """`"text" as i64` is not a conversion the language defines."""
    source = MISMATCHES[0][1]
    payload = _error_payload(_literal_error(source), source)
    fix = payload["fix"]
    assert fix is None or "as i64" not in json.dumps(fix)


def test_an_awaitable_misuse_gets_a_language_shaped_headline() -> None:
    """`async fn` returns an awaitable; arithmetic on it is a misuse.

    The interpreter phrase ("unsupported operand type(s) for +: 'coroutine'
    and 'int'") is not a sentence a Polyglot user can act on, and `note:
    TypeError` names the host exception instead of the language rule.
    """
    error = TypeError("unsupported operand type(s) for +: 'coroutine' and 'int'")
    block = _format_five_line_english(error)
    lines = block.splitlines()
    assert lines[0].startswith("error[E003]: ")
    assert "await" in block
    assert "TypeError" not in block


def test_a_runtime_guard_keeps_its_own_sentence() -> None:
    """A TypeError from an invariant guard is not the coroutine misuse."""
    error = TypeError("Condvar::wait needs a Mutex guard")
    block = _format_five_line_english(error)
    assert "Condvar::wait needs a Mutex guard" in block


# Every lane that cannot express a construct declares a code, and the CLI prints
# it. SPEC 14.9 and `docs/backend-matrix.md` promise one; before, the formatter
# read `code` only for runtime failures, so all three lanes printed codelessly.
LANE_REFUSALS = [
    ("c99", 'fn main() { println!("hi"); }', "E003"),
    ("wasm", 'fn main() { println!("hi"); }', "E003"),
    ("native", 'fn main() { println!("{:?}", [1, 2].tally()); }', "E007"),
]


@pytest.mark.parametrize(("lane", "source", "code"), LANE_REFUSALS)
def test_a_backend_refusal_carries_and_prints_its_code(
    lane: str, source: str, code: str
) -> None:
    """The refusal names a code in the text block and in the JSON payload."""
    with pytest.raises(Exception) as caught:
        get_backend(lane, trusted=True).compile(parse(lex(source)))
    error = caught.value
    assert getattr(error, "code", None) == code, str(error)
    assert (
        _format_five_line_english(error).splitlines()[0].startswith(f"error[{code}]:")
    )
    assert _error_payload(error)["code"] == code


def test_a_host_that_cannot_run_a_lane_is_not_a_code() -> None:
    """`not available on this host` is not a construct refusal, so it has no code."""
    from backends.wasm.codegen import WasmUnavailableError

    capability = WasmUnavailableError("`std:fs`")
    assert capability.code == "E013"
    assert (
        _format_five_line_english(capability).splitlines()[0].startswith("error[E013]:")
    )
    assert "E013:" not in str(capability)

    from backends.jit.backend import JITUnavailableError

    host = JITUnavailableError("the JIT backend requires macOS on Apple Silicon")
    assert getattr(host, "code", None) is None
    assert _format_five_line_english(host).splitlines()[0].startswith("error:")


# ---------------------------------------------------------------------------
# Printing an awaitable is the same misuse as arithmetic on one
# ---------------------------------------------------------------------------

AWAITABLE_MISUSES = {
    "arithmetic": """
async fn work() -> i64 { 41 }
fn main() {
    let f = work();
    let x = f + 1;
    println(x);
}
""",
    "print": """
async fn work() -> i64 { 41 }
fn main() {
    println(work());
}
""",
    "method": """
async fn work() -> i64 { 41 }
fn main() {
    let f = work();
    println(f.len());
}
""",
    "annotation": """
async fn work() -> i64 { 41 }
fn main() {
    let f = work();
    let g: i64 = f;
    println(g);
}
""",
}


@pytest.mark.parametrize("name", sorted(AWAITABLE_MISUSES))
def test_every_awaitable_misuse_reports_one_clean_block(
    tmp_path, capsys, name: str
) -> None:
    """One E003 block, no coroutine repr, no `never awaited` warning.

    Printing an awaitable used to print `<coroutine object work at 0x...>`, and
    every misuse left the coroutine unreferenced, so the interpreter added
    `RuntimeWarning: coroutine 'work' was never awaited` after the diagnostic —
    a second, host-shaped problem in front of the one the user has.
    """
    from api.cli import main

    path = tmp_path / f"{name}.poly"
    path.write_text(AWAITABLE_MISUSES[name].lstrip(), encoding="utf-8")
    assert main(["run", str(path)]) == 1
    captured = capsys.readouterr()
    assert "error[E003]" in captured.err
    assert "await" in captured.err
    assert "coroutine object" not in captured.out + captured.err
    assert "RuntimeWarning" not in captured.err
    assert "never awaited" not in captured.err


def test_diagnostics_redact_paths_environment_and_credentials(monkeypatch) -> None:
    monkeypatch.setenv("POLYGLOT_TEST_SECRET", "s3cr3t-value")

    class LeakyError(Exception):
        pass

    error = LeakyError(
        "failed at /workspace/chats/private/x.poly "
        "token=s3cr3t-value password: swordfish env s3cr3t-value"
    )
    block = _format_five_line_english(error)
    assert "/workspace" not in block
    assert "s3cr3t-value" not in block
    assert "swordfish" not in block
    payload = _error_payload(error)
    text = json.dumps(payload)
    assert "s3cr3t-value" not in text
    assert "swordfish" not in text
    assert "/workspace" not in text


def test_internal_panic_message_is_friendly_and_asks_for_minimal_repro() -> None:
    block = _format_five_line_english(KeyError("secret-state-xyz"))
    assert "internal compiler error" in block
    assert "minimal reproduction" in block
    assert "secret-state-xyz" not in block
