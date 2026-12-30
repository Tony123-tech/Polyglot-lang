"""Phase 8 of the bytecode backend: vectors.

Every parity sample below was run on the reference lane *first* and only kept
when that lane accepted it: the reference enforces ownership before running, so
a program like `let mut v = Vec::new(); v.push(1); let w = v; w.push(2); v.len()`
is an `E009` there, not an aliasing demonstration.  What the reference actually
does, and what this lane now matches:

* `push`/`pop`/`first`/`last`/`get`/`len`/`contains`/`clone`, indexing `v[i]`
  and `for x in v` all answer, `pop`/`first`/`last`/`get` as `Option`;
* a vector prints in *language* format (`["a", "b"]`, `[true, false]`,
  `[P { x: 1 }]`, `[]`), not as a Python list;
* a vector is the one **mutable** aggregate: `push` changes it in place, and
  the VM keeps one object per vector (no copy on `push`);
* `len(v)` and `v.len()` both answer, `v == w` compares contents;
* `vec![1, 2]` and `[1, 2]` are one node, hence one behaviour.

Refused by name: every other method on a vector (`sort`, `insert`, ...) and
`[value; n]`.  Ownership (`E009`) is now checked here too, at the same place
the other lanes check it, so a program the reference refuses is refused here.
"""

from __future__ import annotations

import contextlib
import io
import warnings

import pytest

from backends import get_backend
from bytecode import compile_source
from bytecode.vm import BytecodeUnsupportedError, StructVal, VecVal
from compiler.core.lexer import lex
from compiler.core.parser import parse

PARITY = {
    "new_push_len_pop": (
        "fn main() -> i64 {\n"
        "  let mut v: Vec<i64> = Vec::new();\n"
        "  v.push(1); v.push(2); v.push(3);\n"
        "  println(v.len());\n"
        "  println(v[0]);\n"
        "  println(v.pop());\n"
        "  println(v.first());\n"
        "  println(v.last());\n"
        "  println(v.len());\n"
        "  0\n"
        "}"
    ),
    "push_twice_in_place": (
        "fn main() -> i64 {\n"
        "  let mut v: Vec<i64> = Vec::new();\n"
        "  v.push(1); v.push(2);\n"
        "  println(v.len());\n"
        "  println(v.get(1));\n"
        "  0\n"
        "}"
    ),
    "vec_macro_and_len": (
        "fn main() -> i64 {\n"
        "  let w: Vec<i64> = vec![1, 2, 3];\n"
        "  println(w.len());\n"
        "  0\n"
        "}"
    ),
    "array_literal_is_a_sequence": (
        "fn main() -> i64 {\n"
        "  let w: Vec<i64> = [4, 5];\n"
        "  println(w.len());\n"
        "  println(w[1]);\n"
        "  0\n"
        "}"
    ),
    "clone_then_iterate": (
        "fn main() -> i64 {\n"
        "  let mut v: Vec<i64> = Vec::new();\n"
        "  let mut i = 0;\n"
        "  while i < 3 { v.push(i * 2); i = i + 1; }\n"
        "  let mut sum = 0;\n"
        "  for x in v.clone() { sum = sum + x; }\n"
        "  println(sum);\n"
        "  println(v.len());\n"
        "  0\n"
        "}"
    ),
    "iterate_a_literal": (
        "fn main() -> i64 {\n"
        "  let mut sum = 0;\n"
        "  for x in [1, 2, 3] { sum = sum + x; }\n"
        "  println(sum);\n"
        "  0\n"
        "}"
    ),
    "empty_pop_and_get": (
        "fn main() -> i64 {\n"
        "  let e: Vec<i64> = Vec::new();\n"
        "  println(e.pop());\n"
        "  println(e.get(0));\n"
        "  println(e.first());\n"
        "  0\n"
        "}"
    ),
    "print_format": (
        "struct P { x: i64 }\n"
        "fn main() -> i64 {\n"
        "  let mut s: Vec<String> = Vec::new();\n"
        '  s.push("a"); s.push("b");\n'
        "  println(s);\n"
        "  let b: Vec<bool> = vec![true, false];\n"
        "  println(b);\n"
        "  let p: Vec<P> = vec![P { x: 1 }];\n"
        "  println(p);\n"
        "  let e: Vec<i64> = Vec::new();\n"
        "  println(e);\n"
        "  0\n"
        "}"
    ),
    "struct_field_holds_a_vector": (
        "struct B { items: Vec<i64> }\n"
        "fn main() -> i64 {\n"
        "  let mut b = B { items: Vec::new() };\n"
        "  b.items.push(5);\n"
        "  println(b.items.len());\n"
        "  println(b.items.get(0));\n"
        "  0\n"
        "}"
    ),
    "len_builtin_once": (
        "fn main() -> i64 {\n"
        "  let v: Vec<i64> = vec![1, 2, 3];\n"
        "  println(len(v));\n"
        "  0\n"
        "}"
    ),
    "contains": (
        "fn main() -> i64 {\n"
        "  let v: Vec<i64> = vec![1, 2, 3];\n"
        "  println(v.contains(2));\n"
        "  println(v.contains(9));\n"
        "  0\n"
        "}"
    ),
    "equality_is_contents": (
        "fn main() -> i64 {\n"
        "  let a: Vec<i64> = vec![1, 2];\n"
        "  let b: Vec<i64> = vec![1, 2];\n"
        "  println(a == b);\n"
        "  0\n"
        "}"
    ),
    "vector_of_vectors": (
        "fn main() -> i64 {\n"
        "  let mut outer: Vec<Vec<i64>> = Vec::new();\n"
        "  outer.push(vec![1, 2]);\n"
        "  outer.push(vec![3]);\n"
        "  let mut total = 0;\n"
        "  for inner in outer.clone() { total = total + inner.len(); }\n"
        "  println(total);\n"
        "  0\n"
        "}"
    ),
    "vector_in_a_generator": (
        "fn g() -> Iterator<i64> {\n"
        "  let v: Vec<i64> = vec![7, 8];\n"
        "  for x in v.clone() { yield x; }\n"
        "}\n"
        "fn main() -> i64 {\n"
        "  let it = g();\n"
        "  println(it.resume());\n"
        "  println(it.resume());\n"
        "  println(it.resume());\n"
        "  0\n"
        "}"
    ),
}


def run_reference(source: str) -> tuple[str, object]:
    chunks = io.StringIO()
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", UserWarning)
        with contextlib.redirect_stdout(chunks):
            value = (
                get_backend("python", trusted=True)
                .compile(parse(lex(source)))["main"]()
            )
    return chunks.getvalue(), value


def run_bytecode(source: str) -> tuple[str, object, object]:
    chunks: list[str] = []
    ns = compile_source(source, stdout=chunks.append)
    value = ns["main"]()
    return "".join(chunks), value, ns["__vm__"]


@pytest.mark.parametrize("name", sorted(PARITY))
def test_vectors_match_the_reference_lane(name: str) -> None:
    reference_out, reference_value = run_reference(PARITY[name])
    bytecode_out, bytecode_value, _vm = run_bytecode(PARITY[name])
    assert bytecode_out == reference_out
    assert bytecode_value == reference_value


def test_one_vector_object_no_copy_on_push() -> None:
    """The reference keeps a vector in place; `push` must not rebuild it."""
    _out, _value, vm = run_bytecode(PARITY["push_twice_in_place"])
    vecs = [value for value in vm.heap.objects if isinstance(value, VecVal)]
    assert len(vecs) == 1
    assert vecs[0].items == [1, 2]


def test_push_on_a_collected_vector_is_kept_alive_by_its_slot() -> None:
    """The vector is mutable, so a sweep has to keep the *object* alive with
    the elements it holds."""
    source = (
        "fn main() -> i64 {\n"
        "  let mut keep: Vec<i64> = Vec::new();\n"
        "  keep.push(1);\n"
        "  let mut i = 0;\n"
        "  let mut junk: Vec<i64> = Vec::new();\n"
        "  while i < 200 { junk = vec![i]; i = i + 1; }\n"
        "  keep.push(2);\n"
        "  keep.len()\n"
        "}"
    )
    ns = compile_source(source)
    vm = ns["__vm__"]
    vm.gc_threshold = 20
    assert ns["main"]() == 2
    assert vm.heap.collections > 0
    kept = [value for value in vm.heap.objects if isinstance(value, VecVal)]
    # `keep` (mutated twice) survives; only the *last* `junk` is still in its
    # slot, the other 199 were swept.
    assert len(kept) == 2
    assert [1, 2] in [value.items for value in kept]


def test_a_vector_reaches_the_snapshot_and_decodes() -> None:
    from bytecode.snapshot import decode, snapshot

    _out, _value, vm = run_bytecode(PARITY["print_format"])
    snap = snapshot(vm)
    vec_nodes = [node for node in snap["heap"]["nodes"] if node["$"] == "vec"]
    # `s`, `b`, `p`, `e` — four vectors, each a document node.
    assert len(vec_nodes) == 4
    assert sorted(len(node["items"]) for node in vec_nodes) == [0, 1, 2, 2]

    # Decode the vector-of-structs node: it is the one with a nested element,
    # so it proves an item reference survives the round trip.
    nested_at = next(i for i, node in enumerate(snap["heap"]["nodes"]) if node["$"] == "vec" and node["elem"] == "P")
    nested = decode({"root": {"$": "ref", "i": nested_at}, "nodes": snap["heap"]["nodes"]})
    assert isinstance(nested, VecVal) and nested.elem == "P"
    assert isinstance(nested.items[0], StructVal) and nested.items[0].fields == {"x": 1}


@pytest.mark.parametrize(
    "source, hint",
    [
        ("fn f(v: Vec<i64>) -> i64 { v.sort(); 0 }", "`sort` on a vector"),
        ("fn f(v: Vec<i64>) -> i64 { v.insert(0, 1); 0 }", "`insert` on a vector"),
        (
            "fn f(v: Vec<i64>) -> i64 { v.push(1, 2); 0 }",
            "with 2 argument(s) on a vector",
        ),
        ("fn f() -> i64 { let a: Vec<i64> = [0; 3]; 0 }", "array repeat"),
    ],
)
def test_the_rest_of_the_vector_surface_is_refused_by_name(
    source: str, hint: str
) -> None:
    with pytest.raises(BytecodeUnsupportedError) as caught:
        compile_source(source)
    assert hint in str(caught.value)


def test_ownership_is_checked_before_lowering() -> None:
    """`len(v)` moves `v`; using it afterwards is the reference's `E009`, and
    the VM has to agree rather than quietly run the program."""
    from backends.borrow_checker import BorrowError
    from backends.move_check import MoveError

    source = (
        "fn main() -> i64 {\n"
        "  let v: Vec<i64> = vec![1, 2];\n"
        "  println(len(v));\n"
        "  println(v[0]);\n"
        "  0\n"
        "}"
    )
    with pytest.raises((MoveError, BorrowError)) as caught:
        compile_source(source)
    assert "E009" in str(caught.value)


def test_index_out_of_bounds_is_a_runtime_error_not_a_silent_none() -> None:
    from bytecode.vm import VMError

    ns = compile_source("fn main() -> i64 { let v: Vec<i64> = vec![1]; v[5] }")
    with pytest.raises(VMError, match="out of bounds"):
        ns["main"]()


def test_indexing_a_non_sequence_is_refused_on_both_lanes() -> None:
    """`cli run` answers the shared `E003` for both lanes; reached directly,
    the lowering refuses with its own message.  Either way the program does not
    run, which is the contract."""
    import subprocess
    import sys
    from pathlib import Path

    program = Path("/tmp/bc_phase8_index.poly")
    program.write_text("struct P { x: i64 }\nfn f(p: P) -> i64 { p[0] }\n", encoding="utf-8")
    cli = [sys.executable, "-m", "api.cli", "run", str(program)]
    reference = subprocess.run(cli, capture_output=True, text=True)
    bytecode = subprocess.run(cli + ["--backend", "bytecode"], capture_output=True, text=True)
    assert "indexable" in reference.stdout + reference.stderr
    assert "indexable" in bytecode.stdout + bytecode.stderr

    with pytest.raises(BytecodeUnsupportedError, match="index expression"):
        compile_source(program.read_text())
