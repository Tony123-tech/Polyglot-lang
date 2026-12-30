"""Phase 13 of the bytecode backend: `Option` / `Result` methods.

Every sample below was run on the reference lane first.  What it does there, and
what this lane now matches:

* `Option`: `is_some`, `is_none`, `unwrap`, `unwrap_or`, `map`, `ok_or`;
* `Result`: `is_ok`, `is_err`, `unwrap`, `unwrap_or`, `map`, `ok`, `err`,
  `expect`;
* `map` takes a closure and answers the **wrapper again** (`Some(6)`, `None`,
  `Ok(4)`, `Err('bad')`), and the closure runs only on the present value;
* `ok_or` turns `Some(v)` into `Ok(v)` and `None` into `Err(e)`;
* `ok` / `err` answer `Option`s (`Some(3)`, `None`, `Some('bad')`);
* the two refusals the reference raises are matched word for word:
  `unwrap()` on `None` is ``called `Option::unwrap()` on a `None` value``,
  `unwrap()` on an Err is ``called `Result::unwrap()` on an `Err` value: 'bad'``,
  and `expect("boom")` on an Err is ``boom: 'bad'``.  The *class* differs — the
  reference raises `ValueError` / `RuntimeError`, this VM raises its own
  `VMError` with the same text, the way every other VM error surfaces.

Refused by name, because the reference refuses them too or this phase has no
table entry: `expect` on an `Option` (the reference's message is
"`expect` is not a member of `Option`"), `and_then`, `filter`, `or_else`,
`zip`, and any other name — a lane that guessed would disagree about what runs.
"""

from __future__ import annotations

import contextlib
import io
import warnings

import pytest

from backends import get_backend
from bytecode import compile_source
from bytecode.snapshot import decode, encode
from bytecode.trace import Trace, label_for_op
from bytecode.vm import BytecodeUnsupportedError, EnumVal, VMError
from compiler.analysis.interpolation import expand_inline_args
from compiler.core.lexer import lex
from compiler.core.parser import parse

PARITY = {
    "option_predicates": (
        "fn main() -> i64 {\n"
        "  let a: Option<i64> = Some(3);\n"
        "  let b: Option<i64> = None;\n"
        "  println(a.is_some());\n"
        "  println(b.is_some());\n"
        "  println(a.is_none());\n"
        "  println(b.is_none());\n"
        "  0\n"
        "}"
    ),
    "option_unwrap_and_default": (
        "fn main() -> i64 {\n"
        "  let a: Option<i64> = Some(3);\n"
        "  let b: Option<i64> = None;\n"
        "  println(a.unwrap());\n"
        "  println(b.unwrap_or(9));\n"
        "  println(a.unwrap_or(9));\n"
        "  0\n"
        "}"
    ),
    "option_map": (
        "fn main() -> i64 {\n"
        "  let a: Option<i64> = Some(3);\n"
        "  let b: Option<i64> = None;\n"
        "  println(a.map(|x| x * 2));\n"
        "  println(b.map(|x| x * 2));\n"
        "  println(a.map(|x| x).map(|x| x + 1));\n"
        "  0\n"
        "}"
    ),
    "option_ok_or": (
        "fn main() -> i64 {\n"
        "  let a: Option<i64> = Some(4);\n"
        "  let b: Option<i64> = None;\n"
        "  println(a.ok_or(\"gone\"));\n"
        "  println(b.ok_or(\"gone\"));\n"
        "  0\n"
        "}"
    ),
    "result_predicates": (
        "fn main() -> i64 {\n"
        "  let a: Result<i64, String> = Ok(3);\n"
        "  let b: Result<i64, String> = Err(\"bad\");\n"
        "  println(a.is_ok());\n"
        "  println(b.is_ok());\n"
        "  println(a.is_err());\n"
        "  println(b.is_err());\n"
        "  0\n"
        "}"
    ),
    "result_unwrap_and_default": (
        "fn main() -> i64 {\n"
        "  let a: Result<i64, String> = Ok(3);\n"
        "  let b: Result<i64, String> = Err(\"bad\");\n"
        "  println(a.unwrap());\n"
        "  println(a.unwrap_or(9));\n"
        "  println(b.unwrap_or(9));\n"
        "  println(a.expect(\"boom\"));\n"
        "  0\n"
        "}"
    ),
    "result_map": (
        "fn main() -> i64 {\n"
        "  let a: Result<i64, String> = Ok(3);\n"
        "  let b: Result<i64, String> = Err(\"bad\");\n"
        "  println(a.map(|x| x + 1));\n"
        "  println(b.map(|x| x + 1));\n"
        "  0\n"
        "}"
    ),
    "result_ok_and_err": (
        "fn main() -> i64 {\n"
        "  let a: Result<i64, String> = Ok(3);\n"
        "  let b: Result<i64, String> = Err(\"bad\");\n"
        "  println(a.ok());\n"
        "  println(b.ok());\n"
        "  println(a.err());\n"
        "  println(b.err());\n"
        "  0\n"
        "}"
    ),
    "methods_on_a_parameter": (
        "fn f(o: Option<i64>) -> i64 { o.unwrap_or(7) }\n"
        "fn g(r: Result<i64, String>) -> i64 { r.unwrap_or(8) }\n"
        "fn main() -> i64 {\n"
        "  println(f(Some(2)));\n"
        "  println(f(None));\n"
        "  println(g(Ok(5)));\n"
        "  println(g(Err(\"x\")));\n"
        "  0\n"
        "}"
    ),
    "option_chain": (
        "fn main() -> i64 {\n"
        "  let a: Option<i64> = Some(3);\n"
        "  println(a.map(|x| x).map(|x| x + 1));\n"
        "  println(a.map(|x| x * 3).unwrap());\n"
        "  0\n"
        "}"
    ),
    "result_chain": (
        "fn main() -> i64 {\n"
        "  let b: Result<i64, String> = Err(\"bad\");\n"
        "  println(b.map(|x| x + 1).unwrap_or(7));\n"
        "  0\n"
        "}"
    ),
}

#: The refusals, both sides: `source`, the message fragment each reports.
REFUSED = {
    "option_expect": (
        "fn main() -> i64 {\n"
        "  let b: Option<i64> = None;\n"
        "  b.expect(\"boom\");\n"
        "  0\n"
        "}",
        "`expect` on an Option",
    ),
    "option_and_then": (
        "fn main() -> i64 {\n"
        "  let a: Option<i64> = Some(1);\n"
        "  a.and_then(|x| Some(x));\n"
        "  0\n"
        "}",
        "`and_then` on an Option",
    ),
    "result_or_else": (
        "fn main() -> i64 {\n"
        "  let a: Result<i64, String> = Ok(1);\n"
        "  a.or_else(|e| Ok(0));\n"
        "  0\n"
        "}",
        "`or_else` on a Result",
    ),
    "option_arity": (
        "fn main() -> i64 {\n"
        "  let a: Option<i64> = Some(1);\n"
        "  a.unwrap(2);\n"
        "  0\n"
        "}",
        "`unwrap` with 1 argument(s) on an Option",
    ),
}


def run_reference(source: str) -> tuple[str, object, str]:
    chunks = io.StringIO()
    raised = ""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        try:
            with contextlib.redirect_stdout(chunks):
                value = (
                    get_backend("python", trusted=True)
                    .compile(expand_inline_args(parse(lex(source))))["main"]()
                )
        except Exception as exc:  # noqa: BLE001 - the message is the assertion
            value = None
            raised = f"{type(exc).__name__}: {exc}"
    return chunks.getvalue(), value, raised


def run_bytecode(source: str) -> tuple[str, object, str]:
    chunks: list[str] = []
    ns = compile_source(source, stdout=chunks.append)
    try:
        value = ns["main"]()
        raised = ""
    except VMError as exc:
        value = None
        raised = f"VMError: {exc}"
    return "".join(chunks), value, raised


@pytest.mark.parametrize("name", sorted(PARITY))
def test_wrapper_methods_match_the_reference_lane(name: str) -> None:
    reference_out, reference_value, reference_raised = run_reference(PARITY[name])
    bytecode_out, bytecode_value, bytecode_raised = run_bytecode(PARITY[name])
    assert bytecode_out == reference_out
    assert bytecode_value == reference_value
    assert reference_raised == bytecode_raised == ""


UNWRAP_NONE = """\
fn main() -> i64 {
  let b: Option<i64> = None;
  println(b.unwrap());
  0
}
"""

UNWRAP_ERR = """\
fn main() -> i64 {
  let b: Result<i64, String> = Err("bad");
  println(b.unwrap());
  0
}
"""

EXPECT_ERR = """\
fn main() -> i64 {
  let b: Result<i64, String> = Err("bad");
  println(b.expect("boom"));
  0
}
"""


@pytest.mark.parametrize(
    "source", [UNWRAP_NONE, UNWRAP_ERR, EXPECT_ERR], ids=["none", "err", "expect"]
)
def test_the_error_message_is_the_reference_message(source: str) -> None:
    """The class differs (`VMError` here, `ValueError`/`RuntimeError` there); the
    text is the reference's, which is what a program's output shows."""
    _ref_out, _ref_value, reference_raised = run_reference(source)
    assert reference_raised
    text = reference_raised.split(": ", 1)[1]
    _out, _value, bytecode_raised = run_bytecode(source)
    assert bytecode_raised == f"VMError: {text}"


@pytest.mark.parametrize("name", sorted(REFUSED))
def test_an_unknown_method_is_refused_by_name(name: str) -> None:
    source, fragment = REFUSED[name]
    with pytest.raises(BytecodeUnsupportedError) as caught:
        compile_source(source)
    message = str(caught.value)
    assert fragment in message
    assert "phase" in message


def test_a_map_answer_is_the_wrapper_again() -> None:
    """`Some(3).map(f)` is an `Option`, not the closure's value: the wrapper is
    what the next step of a chain sees."""
    _out, value, _raised = run_bytecode(PARITY["option_ok_or"])
    assert value == 0
    ns = compile_source(PARITY["option_map"], stdout=[].append)
    ns["main"]()
    vm = ns["__vm__"]
    results = [
        obj
        for obj in vm.heap.objects
        if isinstance(obj, EnumVal) and obj.ty == "Option"
    ]
    assert any(item.variant == "Some" and item.payload == (6,) for item in results)
    assert any(item.variant == "None" and not item.payload for item in results)


def test_ok_or_then_map_is_vm_only() -> None:
    """`Option::ok_or(..).map(..)` is a VM-only answer: the reference gets a
    `_Result` and raises `TypeError: '_Result' object is not iterable`, because
    its `map` is the `Option` one.  This lane builds an `Ok` and maps it, which
    is what the source says, so the case is pinned here rather than claimed as
    parity (`docs/bytecode-backend.md` §5)."""
    source = (
        "fn main() -> i64 {\n"
        "  let a: Option<i64> = Some(3);\n"
        "  println(a.ok_or(\"g\").map(|x| x - 1));\n"
        "  0\n"
        "}"
    )
    _ref_out, _ref_value, reference_raised = run_reference(source)
    assert reference_raised.startswith("TypeError: ")
    chunks: list[str] = []
    compile_source(source, stdout=chunks.append)["main"]()
    assert "".join(chunks) == "Ok(2)\n"


def test_a_wrapper_survives_a_collection() -> None:
    """An `Option` holding a struct is reached through the enum payload, so the
    collection walk has to follow it like a field."""
    source = (
        "struct P { x: i64 }\n"
        "fn main() -> i64 {\n"
        "  let keep: Option<P> = Some(P { x: 1 });\n"
        "  let mut i = 0;\n"
        "  let mut junk: Vec<i64> = Vec::new();\n"
        "  while i < 200 { junk = vec![i]; i = i + 1; }\n"
        "  println(keep.unwrap().x);\n"
        "  0\n"
        "}"
    )
    chunks: list[str] = []
    ns = compile_source(source, stdout=chunks.append)
    ns["main"]()
    vm = ns["__vm__"]
    assert chunks == ["1", ""] or "".join(chunks) == "1\n"
    live = [obj for obj in vm.heap.objects if isinstance(obj, EnumVal)]
    assert any(item.variant == "Some" for item in live)


def test_a_wrapper_round_trips_through_a_snapshot() -> None:
    """`Some`/`Err` are data, so a snapshot rebuilds them; a `map` closure is code
    and stays excluded (the snapshot documents it, §phase 9)."""
    source = (
        "fn main() -> i64 {\n"
        "  let a: Option<i64> = Some(3);\n"
        "  let b: Result<i64, String> = Err(\"bad\");\n"
        "  println(a.is_some());\n"
        "  println(b.is_err());\n"
        "  0\n"
        "}"
    )
    chunks: list[str] = []
    ns = compile_source(source, stdout=chunks.append)
    ns["main"]()
    vm = ns["__vm__"]
    payload = encode(vm.heap.objects)
    restored = decode(payload)
    kinds = {
        (obj.ty, obj.variant)
        for obj in restored
        if isinstance(obj, EnumVal)
    }
    assert ("Option", "Some") in kinds
    assert ("Result", "Err") in kinds


def test_each_method_reports_its_own_trace_label() -> None:
    """A label per construct, so a run says which methods it exercised."""
    source = (
        "fn main() -> i64 {\n"
        "  let a: Result<i64, String> = Ok(3);\n"
        "  println(a.is_ok());\n"
        "  println(a.ok());\n"
        "  0\n"
        "}"
    )
    trace = Trace()
    chunks: list[str] = []
    ns = compile_source(source, stdout=chunks.append, trace=trace)
    ns["main"]()
    assert "".join(chunks) == "true\nSome(3)\n"
    for label in ("bc:result:predicate", "bc:result:convert"):
        assert label in trace.hits, label
    assert not [hit for hit in trace.hits if hit.startswith("bc:op:")]

    traces = {
        "RES_MAP": "bc:result:map",
        "OPT_MAP": "bc:option:map",
        "RES_EXPECT": "bc:result:expect",
        "OPT_OK_OR": "bc:option:ok_or",
        "OPT_UNWRAP": "bc:option:unwrap",
        "RES_IS_ERR": "bc:result:predicate",
    }
    for op, label in traces.items():
        assert label_for_op(op) == label
