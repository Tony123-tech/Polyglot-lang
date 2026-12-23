"""`int()` and `float()` refuse a wrapper before any lane runs.

The fuzzer found the shape first: a program called `int()` on an `Option`, the
reference answered a host `TypeError: int() argument must be ... not
'_Option'` at run time, and a lane carried the wrapper through, so the two sides
disagreed about a program that has no value in either. SPEC 2.4.16 puts the
refusal at the conversion, where `check` and `run` both read it, so no case
reaches the reference at all.
"""

from __future__ import annotations

import pytest

from api.cli import main

WRAPPED = {
    "option-into-int": """
fn main() {
    let a: Option<i64> = Some(1);
    let b = int(a);
    println(b);
}
""",
    "result-into-float": """
fn main() {
    let r: Result<i64, String> = Ok(3);
    println(float(r));
}
""",
    "none-into-int": """
fn main() {
    println(int(None));
}
""",
    "inline-call-into-int": """
fn maybe() -> Option<i64> {
    Some(7)
}
fn main() {
    println(int(maybe()));
}
""",
}

LEGAL = {
    "digits-as-string": """
fn main() {
    println(int("42"));
}
""",
    "integer-as-is": """
fn main() {
    println(int(3));
}
""",
    "float-literal": """
fn main() {
    println(float(2));
}
""",
    "local-function-named-int": """
fn int(x: i64) -> i64 {
    x + 1
}
fn main() {
    println(int(4));
}
""",
}


@pytest.mark.parametrize("name", sorted(WRAPPED))
def test_a_wrapper_passed_to_a_scalar_conversion_is_e003(
    tmp_path, capsys, name: str
) -> None:
    path = tmp_path / f"{name}.poly"
    path.write_text(WRAPPED[name].lstrip(), encoding="utf-8")

    assert main(["check", str(path)]) == 1
    checked = capsys.readouterr()
    assert "error[E003]" in checked.err
    assert "unwrap" in checked.err
    assert "TypeError" not in checked.err + checked.out

    assert main(["run", str(path)]) == 1
    ran = capsys.readouterr()
    assert "error[E003]" in ran.err
    assert "unwrap" in ran.err
    assert "TypeError" not in ran.err + ran.out


@pytest.mark.parametrize("name", sorted(LEGAL))
def test_a_number_string_or_local_function_still_converts(
    tmp_path, capsys, name: str
) -> None:
    path = tmp_path / f"{name}.poly"
    path.write_text(LEGAL[name].lstrip(), encoding="utf-8")

    assert main(["check", str(path)]) == 0
    assert capsys.readouterr().err == ""
    assert main(["run", str(path)]) == 0
    assert capsys.readouterr().err == ""


def test_the_refusal_names_the_wrapper_it_saw(tmp_path, capsys) -> None:
    path = tmp_path / "named.poly"
    path.write_text(WRAPPED["option-into-int"].lstrip(), encoding="utf-8")

    assert main(["check", str(path)]) == 1
    err = capsys.readouterr().err
    assert "Option<i64>" in err
    assert "`int()`" in err


#: Every other non-numeric value a conversion can be handed. A container, a
#: struct, a tuple and unit have no reading at all, and each one used to pass
#: `check` and die in CPython with a codeless `TypeError`.
NON_NUMERIC = {
    "vec-into-int": """
fn main() {
    let v = vec![1, 2];
    println(int(v));
}
""",
    "struct-into-int": """
struct P { x: i64 }
fn main() {
    let p = P { x: 1 };
    println(int(p));
}
""",
    "unit-into-int": """
fn main() {
    println(int(()));
}
""",
    "empty-block-into-float": """
fn main() {
    println(float({ 1; }));
}
""",
    "tuple-into-int": """
fn main() {
    let p = (1, 2);
    println(int(p));
}
""",
}


@pytest.mark.parametrize("name", sorted(NON_NUMERIC))
def test_a_value_with_no_numeric_reading_is_e003(tmp_path, capsys, name: str) -> None:
    path = tmp_path / f"{name}.poly"
    path.write_text(NON_NUMERIC[name].lstrip(), encoding="utf-8")

    assert main(["check", str(path)]) == 1
    checked = capsys.readouterr()
    assert "error[E003]" in checked.err
    assert "TypeError" not in checked.err + checked.out

    assert main(["run", str(path)]) == 1
    ran = capsys.readouterr()
    assert "error[E003]" in ran.err
    assert "TypeError" not in ran.err + ran.out


GENERIC = """
fn as_number<T>(x: T) -> i64 {
    int(x)
}

fn main() {
    println(as_number(4));
}
"""


def test_a_generic_argument_is_not_a_misuse(tmp_path, capsys) -> None:
    """`fn as_number<T>(x: T)` converts at every instantiation: no diagnostic."""
    path = tmp_path / "generic.poly"
    path.write_text(GENERIC.lstrip(), encoding="utf-8")

    assert main(["check", str(path)]) == 0
    assert capsys.readouterr().err == ""


def test_a_conversion_the_checker_leaves_open_is_guarded_at_run_time() -> None:
    """A value whose type the check could not pin reaches the guard, not CPython.

    `int(x)` on a type parameter is a promise about every instantiation, so the
    checker says nothing. When the promise is broken at run time the message
    has to name the value and carry the call site — the host's
    `int() argument must be a string...` has neither.
    """
    from backends.python.translator import RuntimeFailure, _runtime_convert

    assert _runtime_convert("12", "int") == 12
    assert _runtime_convert(3.7, "int") == 3
    assert _runtime_convert(3, "float") == 3.0

    with pytest.raises(RuntimeFailure) as caught:
        _runtime_convert(object(), "int", 7, 9)

    assert "`int()` cannot convert object" in str(caught.value)
    assert (caught.value.line, caught.value.col) == (7, 9)
