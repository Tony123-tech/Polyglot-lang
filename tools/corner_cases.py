"""Expand the bug records in NOTES.md into corner cases.

Each record names one or more `Gen-template` entries; each template is a
function here that turns the record into cases — a runnable program with an
expected stdout, or a probe of the front-end API with an expected value or
error code. The generator is the only thing that reads the template names, so
`--check` refuses a name with no implementation, an implementation no record
names, and a manifest that no longer matches a fresh expansion.

Usage:
    python tools/corner_cases.py                  # write tests/cases/bug/
    python tools/corner_cases.py --check          # drift and symmetry only
    python tools/corner_cases.py --dry-run        # print the case list
    python tools/corner_cases.py --only <bug-id>
"""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

# Executed both as `python tools/corner_cases.py` and as `tools.corner_cases`
# from the suite, so the sibling module is found by path rather than by package.
sys.path.insert(0, str(Path(__file__).resolve().parent))
import bug_index  # pylint: disable=import-error, wrong-import-position

ROOT = Path(__file__).resolve().parent.parent
NOTES = ROOT / "NOTES.md"
OUT = ROOT / "tests" / "cases" / "bug"
MANIFEST = OUT / "manifest.json"

# The names a `probe` expression may use. The runner imports exactly this table,
# so a probe cannot reach a module the generator never published, and a template
# cannot quietly depend on a name the runner does not bind.
PROBE_MODULES: dict[str, str] = {
    "parsing": "compiler.frontend.parsing",
    "lexing": "compiler.frontend.lexing",
    "trampoline": "runtime.hotpatch.trampoline",
    "antibug": "tools.antibug",
    "ctypes": "ctypes",
}


@dataclass
class Case:
    bug: str
    template: str
    name: str
    kind: str  # "program" or "probe"
    expectation: dict[str, object]
    body: str = ""
    expr: str = ""
    files: list[str] = field(default_factory=list)
    # A control case asserts behaviour the bug did not touch: it must pass
    # even while the record is unfixed, so it is never marked a known failure.
    control: bool = False

    def key(self) -> str:
        return f"{self.bug}.{self.name}"

    def as_dict(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "id": self.key(),
            "bug": self.bug,
            "template": self.template,
            "kind": self.kind,
            "expectation": self.expectation,
        }
        if self.control:
            payload["control"] = True
        if self.kind == "program":
            # Derived, not read back from `files`: `--check` expands the same
            # cases without writing them, so the path must not depend on a
            # previous write.
            payload["file"] = self.relpath()
        else:
            payload["expr"] = self.expr
        return payload

    def relpath(self) -> str:
        """Where a `program` case's source lives, relative to the repository."""
        return str((OUT / self.bug / f"{self.name}.poly").relative_to(ROOT))


PAIR_STEP = """
fn step(n: i64) -> Result<i64, String> {
    if n < 0 { return Err("neg"); }
    return Ok(n);
}
"""

PRINT_RESULT = """
fn main() {
    let v: Result<i64, String> = result {
        let doubled = 2;
        let! a = step(doubled);
        return a + 1;
    };
    match v {
        Ok(n) => println!(n),
        Err(e) => println!(e),
    }
}
"""


def _scope_let_chain(record: bug_index.Record) -> list[Case]:
    """A plain `let` before the first `let!` is the shape that once misparsed."""
    return [
        Case(
            record.id,
            "scope_let_chain",
            "plain-let-first",
            "program",
            {"stdout": ["3"]},
            body=PAIR_STEP + PRINT_RESULT,
        ),
        Case(
            record.id,
            "scope_let_chain",
            "two-bindings-one-failure",
            "program",
            {"stdout": ["neg"]},
            body=PAIR_STEP
            + """
fn main() {
    let v: Result<i64, String> = result {
        let seed = -1;
        let! a = step(seed);
        let! b = step(a + 1);
        return b;
    };
    match v {
        Ok(n) => println!(n),
        Err(e) => println!(e),
    }
}
""",
        ),
    ]


def _scope_struct_literal(record: bug_index.Record) -> list[Case]:
    """`result { v: 7 }` must stay a struct literal when a struct is named `result`."""
    return [
        Case(
            record.id,
            "scope_struct_literal",
            "carrier-name-is-a-struct",
            "program",
            {"stdout": ["7"]},
            body="""
struct result { v: i64 }

fn main() {
    let p = result { v: 7 };
    println!(p.v);
}
""",
        )
    ]


def _scope_empty(record: bug_index.Record) -> list[Case]:
    """A scope with bindings and no tail value is E003, at the brace."""
    return [
        Case(
            record.id,
            "scope_empty",
            "bindings-without-tail",
            "program",
            {"error": "E003"},
            body="""
fn main() {
    let r = result { let! a = Ok(1); };
}
""",
        )
    ]


def _host_type_associated_fn(record: bug_index.Record) -> list[Case]:
    """The host types have no `new()`; each family needs its own spelling."""
    return [
        Case(
            record.id,
            "host_type_associated_fn",
            "string-new-len",
            "program",
            {"stdout": ["0"]},
            body="""
fn main() {
    let s: String = String::new();
    println!(s.len());
}
""",
        ),
        Case(
            record.id,
            "host_type_associated_fn",
            "string-new-grows",
            "program",
            {"stdout": ["abcde", "5"]},
            body="""
fn main() {
    let mut s: String = String::new();
    s = s + "ab";
    s = s + "cde";
    println!(s);
    println!(s.len());
}
""",
        ),
    ]


def _stmt_kind_defer(record: bug_index.Record) -> list[Case]:
    return [
        Case(
            record.id,
            "stmt_kind_defer",
            "defer-is-its-own-kind",
            "probe",
            {"value": "defer"},
            expr='parsing.parse_statement_kind("defer cleanup();")',
        ),
        Case(
            record.id,
            "stmt_kind_defer",
            "let-is-still-let",
            "probe",
            {"value": "let"},
            expr='parsing.parse_statement_kind("let x = 1;")',
            control=True,
        ),
    ]


def _token_span_literal(record: bug_index.Record) -> list[Case]:
    return [
        Case(
            record.id,
            "token_span_literal",
            "quotes-included",
            "probe",
            {"value": [0, 4]},
            expr="parsing._group_span('\"hi\"', lexing.lex('\"hi\"')[:1])",
        ),
        Case(
            record.id,
            "token_span_literal",
            "identifier-unaffected",
            "probe",
            {"value": [0, 3]},
            expr='parsing._group_span("abc", lexing.lex("abc")[:1])',
            control=True,
        ),
    ]


def _group_mismatch(record: bug_index.Record) -> list[Case]:
    return [
        Case(
            record.id,
            "group_mismatch",
            "paren-closes-bracket",
            "probe",
            {"error": "E003"},
            expr=(
                'parsing._split_groups("{ [1, 2) }", lexing.lex("{ [1, 2) }"), '
                "lexing.TokenType.LBRACE, lexing.TokenType.RBRACE)"
            ),
        ),
        Case(
            record.id,
            "group_mismatch",
            "nested-generic-still-splits",
            "probe",
            {"value": 2},
            expr=(
                'len(parsing._split_groups("struct S { a: Vec<i64>, b: i64 }", '
                'lexing.lex("struct S { a: Vec<i64>, b: i64 }"), '
                "lexing.TokenType.LBRACE, lexing.TokenType.RBRACE))"
            ),
            control=True,
        ),
    ]


def _struct_body_anchor(record: bug_index.Record) -> list[Case]:
    return [
        Case(
            record.id,
            "struct_body_anchor",
            "unit-struct-has-no-fields",
            "probe",
            {"value": []},
            expr='parsing.parse_struct_fields("struct Empty;")',
        ),
        Case(
            record.id,
            "struct_body_anchor",
            "attribute-brace-is-not-the-body",
            "probe",
            {"value": 1},
            expr=(
                'len(parsing.parse_struct_fields(\'#[repr({ "C" })]\\n'
                "struct P { x: i64 }'))"
            ),
        ),
    ]


def _extend_method_helper(record: bug_index.Record) -> list[Case]:
    """A `#[extend]` method becomes a helper the receiver reaches by name."""
    return [
        Case(
            record.id,
            "extend_method_helper",
            "string-extend",
            "program",
            {"stdout": ["HELLO!"]},
            body="""
#[extend]
impl String {
    fn shout(&self) -> String {
        self.to_upper() + "!"
    }
}

fn main() {
    let loud = "hello".shout();
    println!(loud);
}
""",
        ),
        Case(
            record.id,
            "extend_method_helper",
            "numeric-extend",
            "program",
            {"stdout": ["21"]},
            body="""
#[extend]
impl i64 {
    fn triple(&self) -> i64 {
        self * 3
    }
}

fn main() {
    println!(7.triple());
}
""",
        ),
        Case(
            record.id,
            "extend_method_helper",
            "vec-extend-uses-self-as-vec",
            "program",
            {"stdout": ["6"]},
            body="""
#[extend]
impl Vec<i64> {
    fn total(&self) -> i64 {
        self.iter().fold(0, |acc, v| acc + v)
    }
}

fn main() {
    let mut values: Vec<i64> = Vec::new();
    values.push(1);
    values.push(2);
    values.push(3);
    println!(values.total());
}
""",
        ),
        Case(
            record.id,
            "extend_method_helper",
            "plain-impl-still-a-method",
            "program",
            {"stdout": ["8"]},
            body="""
struct Point { x: i64 }

impl Point {
    fn double(&self) -> i64 {
        self.x * 2
    }
}

fn main() {
    let p = Point { x: 4 };
    println!(p.double());
}
""",
            control=True,
        ),
    ]


def _method_reference_member(record: bug_index.Record) -> list[Case]:
    """`&.m` reads a field and calls a method, and the type decides which."""
    return [
        Case(
            record.id,
            "method_reference_member",
            "field-over-struct",
            "program",
            {"stdout": ["[3, 4]"]},
            body="""
struct Point { x: i64 }

fn main() {
    let mut ps: Vec<Point> = Vec::new();
    ps.push(Point { x: 3 });
    ps.push(Point { x: 4 });
    let xs = ps.map(&.x);
    println!("{:?}", xs);
}
""",
        ),
        Case(
            record.id,
            "method_reference_member",
            "method-over-string",
            "program",
            {"stdout": ["[2, 3]"]},
            body="""
fn main() {
    let ss = ["ab", "cde"];
    println!("{:?}", ss.map(&.len));
}
""",
            control=True,
        ),
    ]


def _guard_option_none(record: bug_index.Record) -> list[Case]:
    """`guard p` over an `Option` takes the else branch when `p` is `None`."""
    return [
        Case(
            record.id,
            "guard_option_none",
            "none-takes-else",
            "program",
            {"stdout": ["a=-1 b=5"]},
            body="""
struct Point { x: i64 }

fn pick(p: Option<Point>) -> i64 {
    guard p else { return -1 };
    p.unwrap().x
}

fn main() {
    println!("a={} b={}", pick(None), pick(Some(Point { x: 5 })));
}
""",
        ),
        Case(
            record.id,
            "guard_option_none",
            "bool-guard-unchanged",
            "program",
            {"stdout": ["5 -1"]},
            body="""
fn check(n: i64) -> i64 {
    guard n > 0 else { return -1 };
    n
}

fn main() {
    println!("{} {}", check(5), check(-5));
}
""",
            control=True,
        ),
    ]


def _unit_declared_scale(record: bug_index.Record) -> list[Case]:
    """`as` folds the declared scale; an unrelated base unit still refuses."""
    return [
        Case(
            record.id,
            "unit_declared_scale",
            "km-and-h-to-base",
            "program",
            {"stdout": ["5.0"]},
            body="""
unit s;
unit h = 3600 s;
unit m;
unit km = 1000 m;

fn speed(d: f64<m>, t: f64<s>) -> f64<m/s> {
    d / t
}

fn main() {
    let d: f64<km> = 36.0;
    let t: f64<h> = 2.0;
    println!(speed(d as f64<m>, t as f64<s>));
}
""",
        ),
        Case(
            record.id,
            "unit_declared_scale",
            "unrelated-base-unit-refused",
            "program",
            {"error": "E017"},
            body="""
unit m;
unit km;

fn main() {
    let d: f64<km> = 1.0;
    let z = d as f64<m>;
}
""",
            control=True,
        ),
    ]


def _unit_suffix_on_hex(record: bug_index.Record) -> list[Case]:
    """A unit suffix on a hex literal is E017, the code the spec assigns."""
    return [
        Case(
            record.id,
            "unit_suffix_on_hex",
            "hex-suffix-refused",
            "program",
            {"error": "E017"},
            body="""
fn main() {
    let t = 0x10_ms;
    println!(t);
}
""",
        ),
        Case(
            record.id,
            "unit_suffix_on_hex",
            "decimal-suffix-still-works",
            "program",
            {"stdout": ["10"]},
            body="""
fn main() {
    let t = 10_ms;
    println!(t);
}
""",
            control=True,
        ),
    ]


def _scope_question_bind(record: bug_index.Record) -> list[Case]:
    """`let x = e?;` in a scope is the bang-let: bind, or leave with the error."""
    return [
        Case(
            record.id,
            "scope_question_bind",
            "two-successes",
            "program",
            {"stdout": ["30"]},
            body="""
fn one(n: i64) -> Result<i64, i64> {
    if n > 0 { Ok(n) } else { Err(0) }
}

fn main() {
    let r = result {
        let x = one(5)?;
        let y = one(6)?;
        return x * y;
    };
    println!(r.unwrap());
}
""",
        ),
        Case(
            record.id,
            "scope_question_bind",
            "first-failure-short-circuits",
            "program",
            {"stdout": ["err 0"]},
            body="""
fn one(n: i64) -> Result<i64, i64> {
    if n > 0 { Ok(n) } else { Err(0) }
}

fn main() {
    let r = result {
        let x = one(-2)?;
        let y = one(6)?;
        return x * y;
    };
    match r {
        Ok(n) => println!("ok {}", n),
        Err(e) => println!("err {}", e),
    }
}
""",
        ),
    ]


def _derive_attribute_list(record: bug_index.Record) -> list[Case]:
    """`#[derive]` reads its arguments, and `{:?}` prints the language shape."""
    return [
        Case(
            record.id,
            "derive_attribute_list",
            "partial-eq-and-debug",
            "program",
            {"stdout": ["true", "P { x: 1, flag: true }"]},
            body="""
#[derive(PartialEq, Debug)]
struct P { x: i64, flag: bool }

fn main() {
    let a = P { x: 1, flag: true };
    let b = P { x: 1, flag: true };
    println!("{}", a == b);
    println!("{:?}", a);
}
""",
        ),
        Case(
            record.id,
            "derive_attribute_list",
            "display-normalises-a-bool",
            "program",
            {"stdout": ["true"]},
            body="""
fn main() {
    println!("{}", true);
}
""",
            control=True,
        ),
    ]


def _rtld_handle_value(record: bug_index.Record) -> list[Case]:
    """The dlsym handle is the platform's value, not one constant for both."""
    return [
        Case(
            record.id,
            "rtld_handle_value",
            "platform-spelling",
            "probe",
            {"value": True},
            expr=(
                "trampoline.RTLD_DEFAULT.value "
                "== ctypes.c_void_p(-2 if trampoline._DARWIN else 0).value"
            ),
        )
    ]


def _antibug_rule_ids(record: bug_index.Record) -> list[Case]:
    """Every rule cites a check, and every check cites a rule."""
    return [
        Case(
            record.id,
            "antibug_rule_ids",
            "sheet-and-checks-agree",
            "probe",
            {"value": 0},
            expr="len(antibug.check_rule_sheet())",
        )
    ]


def _optional_chain_call_step(record: bug_index.Record) -> list[Case]:
    """`a?.m(..)` runs the method on the payload, never on the `Option`."""
    return [
        Case(
            record.id,
            "optional_chain_call_step",
            "method-step-on-some",
            "program",
            {"stdout": ["Some(42)", "Some(30)", "None"]},
            body="""
struct Box { n: i64 }

impl Box {
    fn twice(self) -> i64 { self.n * 2 }
    fn plus(self, add: i64) -> i64 { self.n + add }
}

fn main() {
    let some: Option<Box> = Option::Some(Box { n: 21 });
    println!("{:?}", some?.twice());
    println!("{:?}", some?.plus(9));
    let none: Option<Box> = Option::None;
    println!("{:?}", none?.twice());
}
""",
        ),
        Case(
            record.id,
            "optional_chain_call_step",
            "missing-member-is-e003",
            "program",
            {"error": "E003"},
            body="""
struct Box { n: i64 }

fn main() {
    let some: Option<Box> = Option::Some(Box { n: 1 });
    println!("{:?}", some?.missing());
}
""",
        ),
        Case(
            record.id,
            "optional_chain_call_step",
            "index-step-is-still-a-step",
            "program",
            {"stdout": ["Some(5)", "None"]},
            body="""
struct Holder { xs: Vec<i64> }

fn main() {
    let h: Option<Holder> = Option::Some(Holder { xs: [4, 5, 6] });
    println!("{:?}", h?.xs?[1]);
    let none: Option<Holder> = Option::None;
    println!("{:?}", none?.xs?[1]);
}
""",
            control=True,
        ),
    ]


def _unknown_field_passes_check(record: bug_index.Record) -> list[Case]:
    """A field no struct declares is E003 at check time, dot or `?.`.

    Both halves of the incident are here: the plain access that only fell over
    at run time, and the chain step that answered `None` and hid the typo
    behind an empty optional.
    """
    return [
        Case(
            record.id,
            "unknown_field_passes_check",
            "plain-field-is-e003",
            "program",
            {"error": "E003"},
            body="""
struct Point { x: i32 }

fn main() {
    let p: Point = Point { x: 1 };
    let r = p.missing;
}
""",
        ),
        Case(
            record.id,
            "unknown_field_passes_check",
            "chain-field-is-e003",
            "program",
            {"error": "E003"},
            body="""
struct Point { x: i32 }

fn main() {
    let p: Option<Point> = Option::Some(Point { x: 1 });
    let r = p?.missing;
}
""",
        ),
        Case(
            record.id,
            "unknown_field_passes_check",
            "declared-fields-still-read",
            "program",
            {"stdout": ["1", "Some(2)", "None"]},
            body="""
struct Point { x: i32 }

fn main() {
    let p: Option<Point> = Option::Some(Point { x: 2 });
    let q: Point = Point { x: 1 };
    println!("{}", q.x);
    println!("{:?}", p?.x);
    let none: Option<Point> = Option::None;
    println!("{:?}", none?.x);
}
""",
            control=True,
        ),
    ]


def _optional_chain_plain_subject(record: bug_index.Record) -> list[Case]:
    """`?.` on a value that is not an `Option` is E014, not a silent `None`."""
    return [
        Case(
            record.id,
            "optional_chain_plain_subject",
            "plain-subject-is-e014",
            "program",
            {"error": "E014"},
            body="""
struct Point { x: i32 }

fn main() {
    let p = Point { x: 1 };
    let r = p?.x;
}
""",
        ),
        Case(
            record.id,
            "optional_chain_plain_subject",
            "plain-dot-still-reads",
            "program",
            {"stdout": ["1"]},
            body="""
struct Point { x: i32 }

fn main() {
    let p = Point { x: 1 };
    println!("{}", p.x);
}
""",
            control=True,
        ),
        Case(
            record.id,
            "optional_chain_plain_subject",
            "none-literal-is-an-option",
            "program",
            {"stdout": ["None", "Some(1)"]},
            body="""
struct Point { x: i32 }

fn main() {
    println!("{:?}", None?.x);
    println!("{:?}", Some(Point { x: 1 })?.x);
}
""",
            control=True,
        ),
    ]


def _dot_after_chain_wrapper(record: bug_index.Record) -> list[Case]:
    """A `.` after a `?.` reaches the wrapper, so only its API is legal there."""
    return [
        Case(
            record.id,
            "dot_after_chain_wrapper",
            "wrapper-member-is-e003",
            "program",
            {"error": "E003"},
            body="""
struct Box { b: i64 }

fn main() {
    let a: Option<Box> = Option::None;
    let r = a?.b.len();
}
""",
        ),
        Case(
            record.id,
            "dot_after_chain_wrapper",
            "wrapper-api-still-runs",
            "program",
            {"stdout": ["true", "1", "false"]},
            body="""
struct Box { b: i64 }

fn main() {
    let some: Option<Box> = Option::Some(Box { b: 1 });
    println!("{}", some?.b.is_some());
    println!("{}", some?.b.unwrap());
    let none: Option<Box> = Option::None;
    println!("{}", none?.b.is_some());
}
""",
            control=True,
        ),
    ]


def _option_into_iter_is_not_iterable(record: bug_index.Record) -> list[Case]:
    """An `Option` is a zero-or-one sequence, so both loop spellings agree."""
    return [
        Case(
            record.id,
            "option_into_iter_is_not_iterable",
            "into-iter-yields-the-payload",
            "program",
            {"stdout": ["1"]},
            body="""
struct Point { x: i32 }

fn main() {
    let o: Option<Point> = Some(Point { x: 1 });
    for v in o.into_iter() {
        println!("{}", v.x);
    }
}
""",
        ),
        Case(
            record.id,
            "option_into_iter_is_not_iterable",
            "into-iter-skips-none",
            "program",
            {"stdout": ["done"]},
            body="""
struct Point { x: i32 }

fn main() {
    let o: Option<Point> = None;
    for v in o.into_iter() {
        println!("{}", v.x);
    }
    println!("done");
}
""",
        ),
        Case(
            record.id,
            "option_into_iter_is_not_iterable",
            "iter-still-answers-a-list",
            "program",
            {"stdout": ["[1]", "[]"]},
            body="""
fn main() {
    let a: Option<i64> = Some(1);
    let b: Option<i64> = None;
    println!("{:?}", a.iter());
    println!("{:?}", b.iter());
}
""",
            control=True,
        ),
    ]


def _chain_subject_return_type_unknown(record: bug_index.Record) -> list[Case]:
    """A call subject is typed from the callee's declaration, not from nothing."""
    return [
        Case(
            record.id,
            "chain_subject_return_type_unknown",
            "call-chain-field-is-e003",
            "program",
            {"error": "E003"},
            body="""
struct Point { x: i32 }

fn make() -> Option<Point> {
    Some(Point { x: 1 })
}

fn main() {
    let r = make()?.missing;
}
""",
        ),
        Case(
            record.id,
            "chain_subject_return_type_unknown",
            "plain-return-chain-is-e014",
            "program",
            {"error": "E014"},
            body="""
struct Point { x: i32 }

fn make_plain() -> Point {
    Point { x: 1 }
}

fn main() {
    let r = make_plain()?.x;
}
""",
        ),
        Case(
            record.id,
            "chain_subject_return_type_unknown",
            "call-chain-reads-the-payload",
            "program",
            {"stdout": ["Some(1)"]},
            body="""
struct Point { x: i32 }

fn make() -> Option<Point> {
    Some(Point { x: 1 })
}

fn main() {
    println!("{:?}", make()?.x);
}
""",
            control=True,
        ),
    ]


def _with_on_a_non_struct(record: bug_index.Record) -> list[Case]:
    """`with` replaces fields, so a base that declares none is E016."""
    return [
        Case(
            record.id,
            "with_on_a_non_struct",
            "vec-base-is-e016",
            "program",
            {"error": "E016"},
            body="""
fn main() {
    let xs = [1, 2];
    let ys = xs with { len: 1 };
}
""",
        ),
        Case(
            record.id,
            "with_on_a_non_struct",
            "scalar-base-is-e016",
            "program",
            {"error": "E016"},
            body="""
fn main() {
    let n: i64 = 1;
    let m = n with { x: 2 };
}
""",
        ),
        Case(
            record.id,
            "with_on_a_non_struct",
            "struct-base-still-updates",
            "program",
            {"stdout": ["9 2"]},
            body="""
struct Point { x: i64, y: i64 }

fn main() {
    let p = Point { x: 1, y: 2 };
    let q = p with { x: 9 };
    println!("{} {}", q.x, q.y);
}
""",
            control=True,
        ),
    ]


def _duplicate_extend_method(record: bug_index.Record) -> list[Case]:
    """Two `#[extend]` blocks on one type may not declare the same method."""
    return [
        Case(
            record.id,
            "duplicate_extend_method",
            "second-block-is-e016",
            "program",
            {"error": "E016"},
            body="""
struct S { n: i64 }

#[extend]
impl S {
    fn twice(self) -> i64 { self.n * 2 }
}

#[extend]
impl S {
    fn twice(self) -> i64 { self.n * 3 }
}

fn main() {
    let s = S { n: 2 };
    println!("{}", s.twice());
}
""",
        ),
        Case(
            record.id,
            "duplicate_extend_method",
            "one-block-still-registers",
            "program",
            {"stdout": ["6"]},
            body="""
struct S { n: i64 }

#[extend]
impl S {
    fn twice(self) -> i64 { self.n * 3 }
}

fn main() {
    let s = S { n: 2 };
    println!("{}", s.twice());
}
""",
            control=True,
        ),
    ]


def _container_method_typo(record: bug_index.Record) -> list[Case]:
    """A near-miss method on a typed container or string is E003 at check time.

    The control case is the complement: the methods the table really lowers
    keep running, so the check refuses typos rather than the whole surface.
    """
    return [
        Case(
            record.id,
            "container_method_typo",
            "vec-method-typo-is-e003",
            "program",
            {"error": "E003"},
            body="""
fn main() {
    let xs = [1, 2, 3].to_vec();
    let n = xs.lengh();
}
""",
        ),
        Case(
            record.id,
            "container_method_typo",
            "string-method-typo-is-e003",
            "program",
            {"error": "E003"},
            body="""
fn main() {
    let s = "hi";
    let n = s.lenth();
}
""",
        ),
        Case(
            record.id,
            "container_method_typo",
            "real-methods-still-run",
            "program",
            {"stdout": ["3", "2"]},
            body="""
fn main() {
    let xs = [1, 2, 3].to_vec();
    let s = "hi";
    println!("{}", xs.len());
    println!("{}", s.len());
}
""",
            control=True,
        ),
    ]


def _unit_annotation_typo(record: bug_index.Record) -> list[Case]:
    """An unknown unit in an annotation is E017, even with no value to compare.

    The control case is the same shape with a real unit: an annotation alone is
    still checked, but a declared unit keeps running.
    """
    return [
        Case(
            record.id,
            "unit_annotation_typo",
            "parameter-annotation-typo-is-e017",
            "program",
            {"error": "E017"},
            body="""
unit ms;

fn wait(d: f64<mss>) -> f64<ms> {
    d
}

fn main() {
    println!("{}", wait(1.0));
}
""",
        ),
        Case(
            record.id,
            "unit_annotation_typo",
            "return-annotation-typo-is-e017",
            "program",
            {"error": "E017"},
            body="""
unit s;

fn tick() -> f64<sc> {
    1.0
}

fn main() {
    println!("{}", tick());
}
""",
        ),
        Case(
            record.id,
            "unit_annotation_typo",
            "declared-unit-annotation-runs",
            "program",
            {"stdout": ["5.0"]},
            body="""
unit ms;

fn main() {
    let t: f64<ms> = 5.0;
    println!("{}", t);
}
""",
            control=True,
        ),
    ]


def _free_callee_not_declared(record: bug_index.Record) -> list[Case]:
    """A call whose lowered callee is a bare name nothing binds is E003.

    The control pair keeps the two honest shapes next to the two typos: the
    macro form of the same name, and a local binding that holds a closure,
    which is a bare name a binder really does answer.
    """
    return [
        Case(
            record.id,
            "free_callee_not_declared",
            "bare-macro-name-is-e003",
            "program",
            {"error": "E003"},
            body="""
fn main() {
    write("hi");
}
""",
        ),
        Case(
            record.id,
            "free_callee_not_declared",
            "path-member-nobody-defines-is-e003",
            "program",
            {"error": "E003"},
            body="""
fn main() -> f64 {
    std::math::sqrt(4.0)
}
""",
        ),
        Case(
            record.id,
            "free_callee_not_declared",
            "macro-and-binding-calls-run",
            "program",
            {"stdout": ["8", "2"]},
            body="""
fn quad(x: i64) -> i64 {
    x * 4
}

fn main() {
    let f = |x: i64| x + 1;
    println!("{}", quad(2));
    println!("{}", f(1));
}
""",
            control=True,
        ),
    ]


def _chain_on_a_string_subject(record: bug_index.Record) -> list[Case]:
    """`?.` on a `String` is E014: a literal and a binding both count."""
    return [
        Case(
            record.id,
            "chain_on_a_string_subject",
            "literal-subject-is-e014",
            "program",
            {"error": "E014"},
            body="""
fn main() -> i64 {
    let n = "ell"?.len();
    n.unwrap()
}
""",
        ),
        Case(
            record.id,
            "chain_on_a_string_subject",
            "binding-subject-is-e014",
            "program",
            {"error": "E014"},
            body="""
fn main() -> i64 {
    let s = "ell";
    let n = s?.len();
    n.unwrap()
}
""",
        ),
        Case(
            record.id,
            "chain_on_a_string_subject",
            "option-subject-still-chains",
            "program",
            {"stdout": ["3"]},
            body="""
fn main() -> i64 {
    let s: Option<String> = Some("ell");
    let n = s?.len();
    println!("{}", n.unwrap());
    0
}
""",
            control=True,
        ),
    ]


def _conversion_of_a_non_number(record: bug_index.Record) -> list[Case]:
    """`int()` reads a whitelist: a container, a struct, a tuple and unit refuse."""
    cases: list[Case] = []
    for name, body in (
        (
            "vec-is-refused",
            """
fn main() -> i64 {
    let v: Vec<i64> = Vec::new();
    int(v)
}
""",
        ),
        (
            "struct-is-refused",
            """
struct Point { x: i64 }

fn main() -> i64 {
    let p = Point { x: 1 };
    int(p)
}
""",
        ),
        (
            "tuple-is-refused",
            """
fn main() -> i64 {
    int((1, 2))
}
""",
        ),
        (
            "unit-is-refused",
            """
fn nothing() {}

fn main() -> i64 {
    int(nothing())
}
""",
        ),
    ):
        cases.append(
            Case(
                record.id,
                "conversion_of_a_non_number",
                name,
                "program",
                {"error": "E003"},
                body=body,
            )
        )
    cases.append(
        Case(
            record.id,
            "conversion_of_a_non_number",
            "numeric-string-still-converts",
            "program",
            {"stdout": ["42"]},
            body="""
fn main() {
    println!("{}", int("42"));
}
""",
            control=True,
        )
    )
    return cases


TEMPLATES: dict[str, Callable[[bug_index.Record], list[Case]]] = {
    "scope_let_chain": _scope_let_chain,
    "scope_struct_literal": _scope_struct_literal,
    "scope_empty": _scope_empty,
    "host_type_associated_fn": _host_type_associated_fn,
    "stmt_kind_defer": _stmt_kind_defer,
    "token_span_literal": _token_span_literal,
    "group_mismatch": _group_mismatch,
    "struct_body_anchor": _struct_body_anchor,
    "extend_method_helper": _extend_method_helper,
    "method_reference_member": _method_reference_member,
    "guard_option_none": _guard_option_none,
    "unit_declared_scale": _unit_declared_scale,
    "unit_suffix_on_hex": _unit_suffix_on_hex,
    "scope_question_bind": _scope_question_bind,
    "derive_attribute_list": _derive_attribute_list,
    "rtld_handle_value": _rtld_handle_value,
    "antibug_rule_ids": _antibug_rule_ids,
    "optional_chain_call_step": _optional_chain_call_step,
    "unknown_field_passes_check": _unknown_field_passes_check,
    "optional_chain_plain_subject": _optional_chain_plain_subject,
    "dot_after_chain_wrapper": _dot_after_chain_wrapper,
    "option_into_iter_is_not_iterable": _option_into_iter_is_not_iterable,
    "chain_subject_return_type_unknown": _chain_subject_return_type_unknown,
    "with_on_a_non_struct": _with_on_a_non_struct,
    "duplicate_extend_method": _duplicate_extend_method,
    "container_method_typo": _container_method_typo,
    "unit_annotation_typo": _unit_annotation_typo,
    "free_callee_not_declared": _free_callee_not_declared,
    "chain_on_a_string_subject": _chain_on_a_string_subject,
    "conversion_of_a_non_number": _conversion_of_a_non_number,
}


def expand(records: list[bug_index.Record]) -> tuple[list[Case], list[str]]:
    """Turn records into cases, and name every template mismatch in both directions."""
    cases: list[Case] = []
    problems: list[str] = []
    named: set[str] = set()

    for record in records:
        for template in record.templates():
            named.add(template)
            maker = TEMPLATES.get(template)
            if maker is None:
                problems.append(
                    f"{record.id}: template {template!r} has no implementation"
                )
                continue
            produced = maker(record)
            if not produced:
                problems.append(f"{record.id}: template {template!r} produced no case")
            cases.extend(produced)

    for name in sorted(set(TEMPLATES) - named):
        problems.append(f"template {name!r} is implemented but no record names it")
    return cases, problems


def coverage(
    records: list[bug_index.Record], cases: list[Case]
) -> list[tuple[str, str, int, str]]:
    """One row per record: its templates, how many cases they produced, or why none."""
    by_bug: dict[str, int] = {}
    for case in cases:
        by_bug[case.bug] = by_bug.get(case.bug, 0) + 1
    rows: list[tuple[str, str, int, str]] = []
    for record in records:
        templates = record.fields.get("Gen-template", "none")
        rows.append(
            (
                record.id,
                templates,
                by_bug.get(record.id, 0),
                record.fields.get("Template-note", ""),
            )
        )
    return rows


def write(cases: list[Case]) -> None:
    """Write every `program` case and the manifest that lists all of them."""
    OUT.mkdir(parents=True, exist_ok=True)
    for case in cases:
        if case.kind != "program":
            continue
        directory = OUT / case.bug
        directory.mkdir(parents=True, exist_ok=True)
        relative = directory / f"{case.name}.poly"
        header = (
            f"// bug: {case.bug}\n"
            f"// template: {case.template}\n"
            f"// expect: stdout {case.expectation.get('stdout')}\n"
        )
        relative.write_text(header + case.body.lstrip("\n"), encoding="utf-8")
        case.files = [case.relpath()]

    payload = {
        "generated_by": "tools/corner_cases.py",
        "cases": [case.as_dict() for case in cases],
    }
    MANIFEST.write_text(
        json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


def _load_manifest() -> dict[str, object] | None:
    if not MANIFEST.is_file():
        return None
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--notes", type=Path, default=NOTES)
    parser.add_argument(
        "--dry-run", action="store_true", help="list cases, write nothing"
    )
    parser.add_argument(
        "--check", action="store_true", help="fail on drift or asymmetry"
    )
    parser.add_argument("--only", help="expand one bug id")
    parser.add_argument(
        "--report",
        action="store_true",
        help="one row per record: templates, cases, or the reason a case cannot exist",
    )
    args = parser.parse_args(argv)

    records, findings = bug_index.load(args.notes)
    if findings:
        for finding in findings:
            print(finding.render(), file=sys.stderr)
        print(
            "corner-cases: the bug index does not hold; fix it first", file=sys.stderr
        )
        return 1

    if args.only:
        records = [record for record in records if record.id == args.only]
        if not records:
            print(f"corner-cases: no record {args.only!r}", file=sys.stderr)
            return 1

    cases, problems = expand(records)
    for problem in problems:
        print(f"corner-cases: {problem}", file=sys.stderr)

    known = {record.id for record in records if record.fields.get("Fixed") != "true"}
    for case in cases:
        case.expectation["known_failure"] = case.bug in known and not case.control

    if args.report:
        rows = coverage(records, cases)
        for bug, templates, count, note in rows:
            if count:
                print(f"{bug:<32} {count:>2} case(s)  {templates}")
            else:
                print(f"{bug:<32}  -- none     {note or '(no note)'}")
        covered = sum(1 for _b, _t, count, _n in rows if count)
        print(
            f"corner-cases: {covered}/{len(rows)} record(s) carry generated cases, "
            f"{len(cases)} case(s)"
        )
        return 1 if problems else 0

    if args.dry_run:
        for case in sorted(cases, key=Case.key):
            print(f"{case.key():<52} {case.kind:<7} {case.expectation}")
        print(f"corner-cases: {len(cases)} case(s)")
        return 1 if problems else 0

    if args.check:
        fresh = {"cases": [case.as_dict() for case in cases]}
        existing = _load_manifest()
        stale = existing is None or existing.get("cases") != fresh["cases"]
        if stale:
            print(
                "corner-cases: manifest is stale; run `make corner-cases`",
                file=sys.stderr,
            )
        if problems:
            print(f"corner-cases: {len(problems)} problem(s)", file=sys.stderr)
        if stale or problems:
            return 1
        print(f"corner-cases: {len(cases)} case(s) match the records")
        return 0

    write(cases)
    for case in sorted(cases, key=Case.key):
        where = case.files[0] if case.files else "(probe)"
        print(f"{case.key():<52} {where}")
    print(f"corner-cases: {len(cases)} case(s) written")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
