"""Phase 11 of the bytecode backend: `VecDeque<T>` and `HashMap<K, V>`.

Every sample below was run on the reference lane first.  What it does there, and
what this lane now matches:

* a `VecDeque` and a `HashMap` print through **Python's `repr`**, not the
  language format a `Vec` uses: `VecDeque([0, 1, 2])`, `VecDeque(['a'])`,
  `VecDeque([P(x=1)])`, `{'a': 9}`, `{}`, `{1: True}`, `VecDeque([])`;
* a deque is `push_back`/`push_front`/`pop_front`/`pop_back`/`front`/`back`/
  `len`/`get`/`contains`/`clone`, plus `d[i]`, `for x in d.clone()` and
  `len(d.clone())`;
* a map is `insert` (answers the *old* value as `Option`), `get`, `remove`
  (both `Option`), `len`, `contains_key`, `keys`, `values`, `clone`, plus
  `for k in m.clone()`, which walks the **keys**;
* `keys()` and `values()` are vectors, so they print in language format
  (`["a", "b"]`, `[1, 2]`) even though the map itself prints as a dict;
* a deque compares by **identity** (`d == e` is `false` for two equal deques —
  its reference value is a `collections.deque`) and a map compares by
  **contents, order-insensitively** (its reference value is a dict);
* `get` is bounds-checked from zero: `d.get(-1)` is `None` there, not the tail.

Refused by name: any other method on either container, a map read by position
(`m[0]`), a `for` pattern that is not a plain binding (`for (k, v) in m` — the
reference raises a Python `TypeError` on that), `VecDeque::with_capacity`-style
constructors, and `HashSet`, which this phase still does not model.
"""

from __future__ import annotations

import contextlib
import io
import warnings

import pytest

from backends import get_backend
from bytecode import compile_source
from bytecode.snapshot import decode, encode
from bytecode.vm import DequeVal, MapVal, BytecodeUnsupportedError
from compiler.analysis.interpolation import expand_inline_args
from compiler.core.lexer import lex
from compiler.core.parser import parse

PARITY = {
    "deque_push_both_ends": (
        "fn main() -> i64 {\n"
        "  let mut d: VecDeque<i64> = VecDeque::new();\n"
        "  d.push_back(1); d.push_back(2); d.push_front(0);\n"
        "  println(d);\n"
        "  println(d.len());\n"
        "  0\n"
        "}"
    ),
    "deque_pop_both_ends": (
        "fn main() -> i64 {\n"
        "  let mut d: VecDeque<i64> = VecDeque::new();\n"
        "  d.push_back(1); d.push_back(2);\n"
        "  println(d.pop_front());\n"
        "  println(d.pop_back());\n"
        "  println(d.pop_back());\n"
        "  println(d);\n"
        "  0\n"
        "}"
    ),
    "deque_front_back": (
        "fn main() -> i64 {\n"
        "  let mut d: VecDeque<i64> = VecDeque::new();\n"
        "  let empty: VecDeque<i64> = VecDeque::new();\n"
        "  println(empty.front());\n"
        "  println(empty.back());\n"
        "  d.push_back(3); d.push_front(1);\n"
        "  println(d.front());\n"
        "  println(d.back());\n"
        "  0\n"
        "}"
    ),
    "deque_index_and_get": (
        "fn main() -> i64 {\n"
        "  let mut d: VecDeque<i64> = VecDeque::new();\n"
        "  d.push_back(1); d.push_back(2);\n"
        "  println(d[1]);\n"
        "  println(d.get(0));\n"
        "  println(d.get(9));\n"
        "  println(d.get(-1));\n"
        "  0\n"
        "}"
    ),
    "deque_clone_is_a_copy": (
        "fn main() -> i64 {\n"
        "  let mut d: VecDeque<i64> = VecDeque::new();\n"
        "  d.push_back(1); d.push_back(2);\n"
        "  let c = d.clone();\n"
        "  d.push_back(3);\n"
        "  println(c);\n"
        "  println(d);\n"
        "  println(len(d.clone()));\n"
        "  println(d.contains(2));\n"
        "  0\n"
        "}"
    ),
    "deque_print_python_form": (
        "struct P { x: i64 }\n"
        "fn main() -> i64 {\n"
        "  let mut names: VecDeque<String> = VecDeque::new();\n"
        '  names.push_back("a"); names.push_back("b");\n'
        "  println(names);\n"
        "  let mut ps: VecDeque<P> = VecDeque::new();\n"
        "  ps.push_back(P { x: 1 });\n"
        "  println(ps);\n"
        "  let mut os: VecDeque<Option<i64>> = VecDeque::new();\n"
        "  os.push_back(Some(3)); os.push_back(None);\n"
        "  println(os);\n"
        "  let mut nested: VecDeque<Vec<i64>> = VecDeque::new();\n"
        "  nested.push_back(vec![1, 2]);\n"
        "  println(nested);\n"
        "  0\n"
        "}"
    ),
    "deque_for_loop": (
        "fn main() -> i64 {\n"
        "  let mut d: VecDeque<i64> = VecDeque::new();\n"
        "  d.push_back(1); d.push_front(0); d.push_back(2);\n"
        "  let mut total = 0;\n"
        "  for x in d.clone() { total = total + x; }\n"
        "  total\n"
        "}"
    ),
    "deque_equality_is_identity": (
        "fn main() -> i64 {\n"
        "  let mut d: VecDeque<i64> = VecDeque::new();\n"
        "  d.push_back(1);\n"
        "  let mut e: VecDeque<i64> = VecDeque::new();\n"
        "  e.push_back(1);\n"
        "  println(d == e);\n"
        "  println(d == d.clone());\n"
        "  0\n"
        "}"
    ),
    "map_insert_get_len": (
        "fn main() -> i64 {\n"
        '  let mut m: HashMap<String, i64> = HashMap::new();\n'
        '  println(m.insert("a", 1));\n'
        '  println(m.insert("a", 9));\n'
        '  println(m.insert("b", 2));\n'
        "  println(m.len());\n"
        '  println(m.get("a"));\n'
        '  println(m.get("zz"));\n'
        '  println(m.contains_key("b"));\n'
        "  0\n"
        "}"
    ),
    "map_remove": (
        "fn main() -> i64 {\n"
        "  let mut m: HashMap<i64, i64> = HashMap::new();\n"
        "  m.insert(1, 10);\n"
        "  println(m.remove(1));\n"
        "  println(m.remove(1));\n"
        "  println(m.len());\n"
        "  0\n"
        "}"
    ),
    "map_print_keeps_insertion_order": (
        "fn main() -> i64 {\n"
        '  let mut m: HashMap<String, i64> = HashMap::new();\n'
        '  m.insert("c", 3); m.insert("a", 1); m.insert("b", 2);\n'
        "  m.insert(\"a\", 9);\n"
        "  println(m);\n"
        "  let empty: HashMap<i64, i64> = HashMap::new();\n"
        "  println(empty);\n"
        "  0\n"
        "}"
    ),
    "map_keys_and_values_are_vectors": (
        "fn main() -> i64 {\n"
        '  let mut m: HashMap<String, i64> = HashMap::new();\n'
        '  m.insert("a", 1); m.insert("b", 2);\n'
        "  println(m.keys());\n"
        "  println(m.values());\n"
        "  println(len(m.keys()));\n"
        "  0\n"
        "}"
    ),
    "map_equality_ignores_order": (
        "fn main() -> i64 {\n"
        "  let mut m: HashMap<i64, i64> = HashMap::new();\n"
        "  m.insert(1, 10); m.insert(2, 20);\n"
        "  let mut n: HashMap<i64, i64> = HashMap::new();\n"
        "  n.insert(2, 20); n.insert(1, 10);\n"
        "  println(m == n);\n"
        "  let mut s: HashMap<i64, i64> = HashMap::new();\n"
        "  s.insert(1, 99); s.insert(2, 20);\n"
        "  println(m == s);\n"
        "  0\n"
        "}"
    ),
    "map_for_loop_walks_keys": (
        "fn main() -> i64 {\n"
        "  let mut m: HashMap<i64, i64> = HashMap::new();\n"
        "  m.insert(1, 10); m.insert(2, 20);\n"
        "  let mut total = 0;\n"
        "  for k in m.clone() { total = total + k; }\n"
        "  total\n"
        "}"
    ),
    "map_clone_is_a_copy": (
        "fn main() -> i64 {\n"
        "  let mut m: HashMap<i64, i64> = HashMap::new();\n"
        "  m.insert(1, 10);\n"
        "  let n = m.clone();\n"
        "  m.insert(2, 20);\n"
        "  println(n);\n"
        "  println(m);\n"
        "  0\n"
        "}"
    ),
    "map_of_vectors_print": (
        "fn main() -> i64 {\n"
        '  let mut m: HashMap<String, Vec<i64>> = HashMap::new();\n'
        '  m.insert("a", vec![1, 2]);\n'
        "  println(m);\n"
        "  0\n"
        "}"
    ),
    "containers_inside_a_struct": (
        "struct Box { d: VecDeque<i64>, m: HashMap<i64, i64> }\n"
        "fn main() -> i64 {\n"
        "  let mut d: VecDeque<i64> = VecDeque::new();\n"
        "  d.push_back(1);\n"
        "  let mut m: HashMap<i64, i64> = HashMap::new();\n"
        "  m.insert(2, 3);\n"
        "  let b = Box { d, m };\n"
        "  println(b);\n"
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
                .compile(expand_inline_args(parse(lex(source))))["main"]()
            )
    return chunks.getvalue(), value


def run_bytecode(source: str) -> tuple[str, object, object]:
    chunks: list[str] = []
    ns = compile_source(source, stdout=chunks.append)
    value = ns["main"]()
    return "".join(chunks), value, ns["__vm__"]


@pytest.mark.parametrize("name", sorted(PARITY))
def test_containers_match_the_reference_lane(name: str) -> None:
    reference_out, reference_value = run_reference(PARITY[name])
    bytecode_out, bytecode_value, _vm = run_bytecode(PARITY[name])
    assert bytecode_out == reference_out
    assert bytecode_value == reference_value


def test_one_deque_object_no_copy_on_push() -> None:
    """`push_back` changes the deque in place, like `Vec::push`."""
    _out, _value, vm = run_bytecode(PARITY["deque_push_both_ends"])
    deques = [value for value in vm.heap.objects if isinstance(value, DequeVal)]
    assert len(deques) == 1
    assert deques[0].items == [0, 1, 2]


def test_one_map_object_no_copy_on_insert() -> None:
    _out, _value, vm = run_bytecode(PARITY["map_insert_get_len"])
    maps = [value for value in vm.heap.objects if isinstance(value, MapVal)]
    assert len(maps) == 1
    assert [key for key, _value in maps[0].pairs] == ["a", "b"]


def test_a_deque_and_a_map_survive_a_collection() -> None:
    """Both are mutable aggregates, so the reachability walk has to follow
    their contents, not just the object a slot names."""
    source = (
        "struct P { x: i64 }\n"
        "fn main() -> i64 {\n"
        "  let mut keep: VecDeque<P> = VecDeque::new();\n"
        "  keep.push_back(P { x: 1 });\n"
        "  let mut table: HashMap<i64, P> = HashMap::new();\n"
        "  table.insert(1, P { x: 2 });\n"
        "  let mut i = 0;\n"
        "  let mut junk: Vec<i64> = Vec::new();\n"
        "  while i < 200 { junk = vec![i]; i = i + 1; }\n"
        "  let mut total = 0;\n"
        "  for p in keep.clone() { total = total + p.x; }\n"
        "  let got = match table.get(1) { Some(p) => p.x, None => 0 };\n"
        "  println(total + got);\n"
        "  0\n"
        "}"
    )
    out, _value, _vm = run_bytecode(source)
    assert out == "3\n"


def test_a_deque_and_a_map_reach_the_snapshot_and_decode() -> None:
    source = (
        'fn main() -> i64 { let mut d: VecDeque<i64> = VecDeque::new(); '
        "d.push_back(1); d.push_back(2);\n"
        "  let mut m: HashMap<i64, i64> = HashMap::new(); m.insert(7, 8);\n"
        "  0 }"
    )
    _out, _value, vm = run_bytecode(source)
    graph = encode([value for value in vm.heap.objects])
    rebuilt = decode(graph)
    deques = [value for value in rebuilt if isinstance(value, DequeVal)]
    maps = [value for value in rebuilt if isinstance(value, MapVal)]
    assert deques and deques[0].items == [1, 2]
    assert maps and maps[0].pairs == [(7, 8)]


def test_a_deque_inside_a_map_snapshots_as_a_reference() -> None:
    """A shared child stays shared: the graph names it once."""
    source = (
        "fn main() -> i64 {\n"
        "  let mut m: HashMap<i64, VecDeque<i64>> = HashMap::new();\n"
        "  let mut d: VecDeque<i64> = VecDeque::new();\n"
        "  d.push_back(1);\n"
        "  m.insert(1, d);\n"
        "  0\n"
        "}"
    )
    _out, _value, vm = run_bytecode(source)
    graph = encode([value for value in vm.heap.objects])
    kinds = [node["$"] for node in graph["nodes"]]
    assert kinds.count("deque") == 1
    assert kinds.count("map") == 1


@pytest.mark.parametrize(
    "source, needle",
    [
        # A method the phase does not implement, on each container.
        (
            "fn main() -> i64 { let d: VecDeque<i64> = VecDeque::new(); "
            "d.pop_left(); 0 }",
            "`pop_left` on a VecDeque",
        ),
        (
            "fn main() -> i64 { let m: HashMap<i64, i64> = HashMap::new(); "
            "m.clear(); 0 }",
            "`clear` on a HashMap",
        ),
        # Right name, wrong argument count.
        (
            "fn main() -> i64 { let m: HashMap<i64, i64> = HashMap::new(); "
            "m.insert(1); 0 }",
            "`insert` with 1 argument(s) on a HashMap",
        ),
        # A map is read by key, not by position.
        (
            "fn main() -> i64 { let m: HashMap<i64, i64> = HashMap::new(); "
            "let x = m[0]; 0 }",
            "index expression",
        ),
        # Constructors outside `new`.
        (
            "fn main() -> i64 { let d: VecDeque<i64> = "
            "VecDeque::with_capacity(4); 0 }",
            "`VecDeque::with_capacity`",
        ),
        # `HashSet` is not modelled in this phase at all.
        (
            "fn main() -> i64 { let s: HashSet<i64> = HashSet::new(); 0 }",
            "`HashSet::new`",
        ),
        # The reference raises a Python `TypeError` on tuple unpacking here.
        (
            "fn main() -> i64 { let mut m: HashMap<i64, i64> = HashMap::new(); "
            "m.insert(1, 2); let mut t = 0; "
            "for (k, v) in m.clone() { t = t + k; } t }",
            "pattern PTuple in `for`",
        ),
    ],
)
def test_the_rest_of_the_container_surface_is_refused_by_name(
    source: str, needle: str
) -> None:
    with pytest.raises(BytecodeUnsupportedError) as caught:
        compile_source(source)
    assert needle in str(caught.value)
    assert "unsupported by bytecode backend" in str(caught.value)


def test_the_container_labels_are_traceable() -> None:
    """Both containers report their own coverage labels, not a vector's."""
    from bytecode import Trace

    trace = Trace()
    ns = compile_source(PARITY["map_keys_and_values_are_vectors"], trace=trace,
                        stdout=lambda _text: None)
    ns["main"]()
    assert {"bc:map:new", "bc:map:method"} <= trace.hits
    trace = Trace()
    ns = compile_source(PARITY["deque_push_both_ends"], trace=trace,
                        stdout=lambda _text: None)
    ns["main"]()
    assert {"bc:deque:new", "bc:deque:method"} <= trace.hits
