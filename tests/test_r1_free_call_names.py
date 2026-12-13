"""R1-5: a call to a name nothing declares is refused before it runs.

The drift this guards: `check` translated the call, the caller never `exec`ed
it, and `run` died on a bare `NameError` that the five-line formatter rewrote
as `E003 ... at: <unknown>`. Both entry points share this translation tail,
so both now report the same E003 with the call's real span.
"""

from __future__ import annotations

import contextlib
import io

import pytest

from api.cli import main
from backends.errors import TranslateError
from backends.registry import get_backend
from compiler.analysis.names import (
    bound_names,
    callable_candidates,
    declared_functions,
)
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _compile(source: str) -> None:
    get_backend("python", trusted=True).compile(parse(lex(source)))


def _cli(tmp_path, command: str, source: str) -> tuple[int, str]:
    path = tmp_path / "case.poly"
    path.write_text(source + "\n", encoding="utf-8")
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr):
        code = main([command, str(path)])
    return code, stderr.getvalue()


def test_a_bare_call_to_a_macro_name_is_refused() -> None:
    with pytest.raises(TranslateError) as raised:
        _compile('fn main() { println("hi"); }')
    error = raised.value
    assert "unknown function `println`" in str(error)
    assert error.code == "E003"
    assert error.name == "println"
    assert "println!" in error.suggestions


def test_the_macro_form_of_that_name_still_lowers() -> None:
    assert _compile('fn main() { println!("{}", 1 + 2); }') is None


def test_a_qualified_call_no_module_defines_is_refused() -> None:
    with pytest.raises(TranslateError) as raised:
        _compile('fn main() { let s = str::concat("a", "b"); }')
    message = str(raised.value)
    assert "unknown name `concat` in `str::concat`" in message
    assert "is a method of a receiver" in message


def test_a_path_fallback_that_no_host_name_answers_is_refused() -> None:
    with pytest.raises(TranslateError) as raised:
        _compile("fn main() -> f64 { std::math::sqrt(4.0) }")
    assert "unknown name `sqrt` in `std::math::sqrt`" in str(raised.value)


def test_a_path_that_lands_on_a_host_builtin_still_lowers() -> None:
    assert _compile("fn main() -> i64 { std::math::abs(-3) }") is None


def test_calls_that_a_binding_can_answer_still_lower() -> None:
    assert _compile("fn main() -> i64 { let f = |x: i64| x + 1; f(1) }") is None
    assert (
        _compile("fn dup(n: i64) -> i64 { n * 2 }\nfn main() -> i64 { dup(3) }") is None
    )
    assert _compile("fn main() { let xs = vec![1]; drop(xs); }") is None
    assert (
        _compile("fn main() -> i64 { let o: Option<i64> = Some(1); o.unwrap() }")
        is None
    )


def test_a_far_typo_carries_no_suggestion() -> None:
    with pytest.raises(TranslateError) as raised:
        _compile("fn main() { frobnicate(1); }")
    assert raised.value.suggestions == []
    assert "unknown function `frobnicate`" in str(raised.value)


def test_check_and_run_report_the_same_error_at_the_same_span(tmp_path) -> None:
    source = 'fn main() {\n    println("hi");\n}'
    check_code, check_err = _cli(tmp_path, "check", source)
    run_code, run_err = _cli(tmp_path, "run", source)
    assert check_code == 1
    assert run_code == 1
    assert check_err == run_err
    assert "at: <unknown>" not in check_err
    assert "line 2" in check_err


def test_the_names_walk_sees_every_binder_shape() -> None:
    program = parse(
        lex(
            """
fn helper(n: i64) -> i64 { n }
fn main() -> i64 {
    let total = 0;
    let f = |x: i64| x;
    for item in 0..3 { let copy = item; }
    let (a, b) = (1, 2);
    helper(a + b + f(total))
}
"""
        )
    )
    names = bound_names(program)
    assert {"total", "f", "x", "item", "copy", "a", "b", "n"} <= names
    assert declared_functions(program) == {"helper", "main"}
    assert declared_functions(program) <= callable_candidates(program)


def test_a_function_inside_an_inline_module_is_callable_by_path() -> None:
    source = """
mod inner {
    pub fn helper() -> i64 { 7 }
}

fn main() -> i64 { inner::helper() }
"""
    assert _compile(source) is None


def test_a_host_function_the_namespace_defines_is_not_refused() -> None:
    assert (
        _compile('fn main() { println!("{}", encode_uri_component("a b&c")); }') is None
    )


def test_a_name_the_configuration_dropped_stays_callable(tmp_path) -> None:
    # 10.202 removes the item, and `cfg!` folds the branch that calls it away.
    # The call site is still source text, so the name is known but absent.
    source = """
#[cfg(feature = "x")]
fn picked() -> i64 { 2 }

fn fallback() -> i64 { 1 }

fn main() -> i64 {
    if cfg!(feature = "x") { picked() } else { fallback() }
}
"""
    check_code, _ = _cli(tmp_path, "check", source)
    assert check_code == 0


def test_pyo3_new_err_is_an_error_value_on_this_lane() -> None:
    source = """
fn main() -> Result<i64, String> {
    Err("x").map_err(|_e| pyo3::exceptions::PyRuntimeError::new_err("changed"))
}
"""
    assert _compile(source) is None
