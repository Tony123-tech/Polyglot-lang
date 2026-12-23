"""The scope walk answers what the program-wide name set cannot.

`compiler/analysis/names.py` collects every name *some* binder introduces, which
is enough to refuse a typo that matches nothing. It cannot refuse a name that a
different function binds, and that is the shape `NOTES.md` recorded as
`unknown-name-passes-check`: `check` passed, `run` raised `NameError`.

These cases pin the walk itself: what it binds where, what it refuses, and the
three surfaces it deliberately does not read (a braced macro's token text, a
`Path`, a type position).
"""

from __future__ import annotations

from compiler.analysis.scope import Resolver, unresolved
from compiler.core.lexer import Lexer
from compiler.core.parser import Parser


def _program(source: str):
    return Parser(Lexer(source).lex()).parse_program()


def _names(source: str, allow: set[str] | None = None) -> list[str]:
    return [finding.name for finding in unresolved(_program(source), allow or ())]


def test_a_binding_in_another_function_does_not_answer_this_one():
    source = """
fn width() -> i64 { let w = 4; w }
fn main() -> i64 {
    println!("{}", w);
    0
}
"""
    assert _names(source) == ["w"]


def test_a_name_nothing_binds_is_reported_with_its_position():
    findings = unresolved(
        _program('fn main() -> i64 {\n    println!("{}", totl);\n    0\n}\n')
    )
    assert [(finding.name, finding.line) for finding in findings] == [("totl", 2)]


def test_a_parameter_resolves_inside_its_own_function_only():
    source = """
fn echo(value: i64) -> i64 { value }
fn main() -> i64 {
    println!("{}", value);
    0
}
"""
    assert _names(source) == ["value"]


def test_a_let_binds_after_its_initialiser():
    # `let x = x;` reads the outer `x`, so the initialiser must not see the
    # binding it is about to create.
    source = """
fn main() -> i64 {
    let x = 1;
    let x = x + 1;
    x
}
"""
    assert _names(source) == []


def test_a_for_pattern_binds_only_inside_the_body():
    source = """
fn main() -> i64 {
    for item in [1, 2] { println!("{}", item); }
    println!("{}", item);
    0
}
"""
    assert _names(source) == ["item"]


def test_a_match_arm_binds_its_own_pattern():
    source = """
fn main() -> i64 {
    match 3 {
        n if n > 0 => n,
        _ => 0,
    }
}
"""
    assert _names(source) == []


def test_a_match_binding_does_not_leak_into_the_next_arm():
    source = """
fn main() -> i64 {
    match 3 {
        n => n,
        _ => n,
    }
}
"""
    assert _names(source) == ["n"]


def test_a_closure_parameter_resolves_inside_the_closure_only():
    source = """
fn main() -> i64 {
    let f = |x: i64| x + 1;
    println!("{}", x);
    f(1)
}
"""
    assert _names(source) == ["x"]


def test_guard_let_binds_the_rest_of_the_scope():
    source = """
fn main() -> i64 {
    guard let Some(v) = Some(2) else { return -1; };
    v
}
"""
    assert _names(source) == []


def test_a_binding_a_macro_introduces_is_not_read_because_the_payload_is_text():
    # `select!`'s arms arrive as raw token text, so a name it binds cannot be
    # resolved from the parsed tree; the walk must not invent a finding.
    source = """
fn main() -> i64 {
    select! { value = Some(1) => value, }
}
"""
    report = unresolved(_program(source))
    assert all(finding.name != "value" for finding in report) or report == []


def test_a_path_is_opaque():
    assert _names('fn main() -> i64 { std::fs::read("x"); 0 }') == []


def test_the_prelude_answers_its_own_names():
    assert _names("fn main() -> i64 { let o = Some(1); 0 }") == []


def test_a_host_name_resolves_only_when_the_caller_allows_it():
    source = 'fn main() -> i64 { split("a,b", ","); 0 }'
    assert _names(source) == ["split"]
    assert _names(source, {"split"}) == []


def test_a_scalar_type_spelling_is_not_a_value():
    # `bitcast!(x, u32)` puts a type in an argument position, and a macro's
    # arguments are parsed as expressions.
    source = """
fn main() -> i64 {
    let x: f32 = 1.0;
    bitcast!(x, u32);
    0
}
"""
    assert _names(source) == []


def test_the_resolver_keeps_the_node_it_refused():
    findings = unresolved(_program("fn main() -> i64 { missing }\n"))
    assert len(findings) == 1
    assert findings[0].node is not None
    assert (
        Resolver(_program("fn main() -> i64 { missing }\n")).run()[0].name == "missing"
    )
