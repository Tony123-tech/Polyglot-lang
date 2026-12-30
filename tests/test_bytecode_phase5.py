"""Phase 5 of the bytecode backend: TRACE_LABEL and the coverage ledger.

The fuzz suite measures a lane by the lowering branches it takes.  A VM's
interesting paths are the ones a *run* takes, so this phase gives the bytecode
lane the same kind of ledger, filled from the instructions the VM executed.

Acceptance for this phase:

1. tracing is opt-in and changes nothing else: the same program produces the
   same stdout and the same return value with tracing on and off, and the
   lowered instruction stream is identical either way (no label instruction was
   inserted, so every ``pc`` a test pins stays put);
2. the labels mean constructs, not opcode numbers, and the two that depend on
   the exit that reached them are reported correctly (``bc:defer:run:error``
   versus ``bc:defer:run:normal``, ``bc:gen:yield`` versus ``bc:gen:resume``);
3. every label in ``TARGETS`` is reachable from a small corpus, so a published
   coverage number is not diluted by dead targets;
4. an instruction with no table entry reports ``bc:op:<NAME>`` rather than
   disappearing — that gap is the signal to extend the table;
5. the ledger merges across runs, keeps its shape stable in JSON, and reports a
   coverage share against ``TARGETS``.

Nothing here touches ``tools/``: the shared fuzz cache covers the lowering
lanes, and mixing a VM's run-time labels into that one would make "coverage"
mean two things at once.  This ledger is separate on purpose.
"""

from __future__ import annotations

import json
import pathlib
import subprocess
import sys

import pytest

from bytecode import TARGETS, Trace, compile_source

ROOT = pathlib.Path(__file__).resolve().parents[1]

#: One program per construct family; together they must reach every target.
CORPUS = {
    "values_and_arith": (
        "struct P { x: i64 }\n"
        "enum E { A, B(i64) }\n"
        "fn main() -> i64 {\n"
        "  let p = P { x: 3 };\n"
        "  let e = E::B(2);\n"
        "  let n = -p.x;\n"
        "  let m = !(n > 0);\n"
        "  if m { n } else { 0 }\n"
        "}"
    ),
    "closure": (
        "fn main() -> i64 {\n"
        "  let mut n = 1;\n"
        "  let f = |x: i64| x + n;\n"
        "  n = 4;\n"
        "  f(2)\n"
        "}"
    ),
    "defer_on_both_exits": (
        'fn g(x: i64) -> Result<i64, String> { if x > 0 { Ok(x) } else { Err("neg") } }\n'
        "fn h(x: i64) -> Result<i64, String> {\n"
        '  defer println("d");\n'
        '  errdefer println("e");\n'
        "  let v = g(x)?;\n"
        "  Ok(v)\n"
        "}\n"
        "fn main() -> i64 { h(1); h(-1); 0 }"
    ),
    "generator": (
        "fn inner() -> Iterator<i64> { yield 1; }\n"
        "fn outer() -> Iterator<i64> { yield 0; yield from inner(); }\n"
        "fn main() -> i64 {\n"
        "  let it = outer();\n"
        "  println(it.resume());\n"
        "  println(it.send(5));\n"
        "  println(it.resume());\n"
        "  0\n"
        "}"
    ),
    "generator_loop": (
        "fn c() -> Iterator<i64> { let mut i = 0; while i < 3 { yield i; i = i + 1; } }\n"
        "fn main() -> i64 {\n"
        "  let mut total = 0;\n"
        "  for v in c() { total = total + v; }\n"
        "  total\n"
        "}"
    ),
    "match": (
        "struct P { x: i64 }\n"
        "enum E { A, B(i64) }\n"
        "fn look(e: E, p: P, o: Option<i64>) -> i64 {\n"
        "  match e {\n"
        "    E::A => 1,\n"
        "    E::B(n) => n,\n"
        "  }\n"
        "}\n"
        "fn main() -> i64 {\n"
        "  let p = P { x: 2 };\n"
        "  let a = look(E::B(7), P { x: 2 }, Some(1));\n"
        "  let b = match p { P { x } => x };\n"
        "  let c = match Some(3) { Some(v) => v, None => 0 };\n"
        "  a + b + c\n"
        "}"
    ),
    "vec": (
        "fn main() -> i64 {\n"
        "  let mut v: Vec<i64> = Vec::new();\n"
        "  v.push(1); v.push(2);\n"
        "  let first = v[0];\n"
        "  let tail = v.clone();\n"
        "  v.push(3);\n"
        "  first + v.len() + tail.len()\n"
        "}"
    ),
    "format": (
        "struct P { x: i64 }\n"
        "fn main() -> i64 {\n"
        "  let p = P { x: 3 };\n"
        '  let a = format!("{} {:?}", p.x, p.x);\n'
        "  len(a)\n"
        "}"
    ),
    "containers": (
        "fn main() -> i64 {\n"
        "  let mut d: VecDeque<i64> = VecDeque::new();\n"
        "  d.push_back(1); d.push_front(0);\n"
        "  let a = d.pop_back();\n"
        "  let b = d.front();\n"
        "  let n = d.len();\n"
        "  let mut m: HashMap<i64, i64> = HashMap::new();\n"
        "  m.insert(1, 2);\n"
        "  let g = m.get(1);\n"
        "  let has = m.contains_key(2);\n"
        "  let ks = m.keys();\n"
        "  m.remove(1);\n"
        "  n + len(ks)\n"
        "}"
    ),
    "numbers": (
        "fn main() -> i64 {\n"
        "  let a: i8 = 127;\n"
        "  let b = a + 1;\n"
        "  let f: f32 = 1.0 / 3.0;\n"
        "  let d: f64 = 1.5;\n"
        "  let c: char = 'x';\n"
        "  let i = 'A' as i64;\n"
        "  let ch = 66 as char;\n"
        "  println(b); println(f); println(d); println(c); println(i); println(ch);\n"
        "  0\n"
        "}"
    ),
    "wrappers": (
        "fn main() -> i64 {\n"
        "  let a: Option<i64> = Some(3);\n"
        "  let b: Option<i64> = None;\n"
        "  let some = a.is_some();\n"
        "  let none = b.is_none();\n"
        "  let one = a.unwrap();\n"
        "  let two = a.map(|x| x + 1).unwrap();\n"
        "  let r: Result<i64, String> = a.ok_or(\"g\");\n"
        "  let good = r.is_ok();\n"
        "  let bad = b.ok_or(\"e\").is_err();\n"
        "  let three = r.unwrap();\n"
        "  let four = r.map(|x| x * 2).unwrap();\n"
        "  let five = r.expect(\"boom\");\n"
        "  let back = r.ok();\n"
        "  let why = r.err();\n"
        "  one + two + three + four + five\n"
        "}"
    ),
    "host": (
        "fn main() -> i64 {\n"
        "  let f = __time_now_ms;\n"
        "  let a = f();\n"
        "  let b = __time_sleep_ms(1);\n"
        "  a > 0\n"
        "}"
    ),
}


def trace_of(source: str) -> Trace:
    trace = Trace()
    ns = compile_source(source, trace=trace, stdout=lambda _text: None)
    ns["main"]()
    return trace


def test_every_target_is_reachable() -> None:
    """A dead label would quietly lower every run's coverage share."""
    hits: set[str] = set()
    for name in sorted(CORPUS):
        hits |= trace_of(CORPUS[name]).hits
    missing = [label for label in TARGETS if label not in hits]
    assert missing == [], f"no corpus program reaches {missing}"


def test_the_exit_that_reached_a_defer_is_what_labels_it() -> None:
    trace = trace_of(CORPUS["defer_on_both_exits"])
    assert "bc:defer:run:error" in trace.hits
    assert "bc:defer:run:normal" in trace.hits


def test_a_second_visit_to_a_yield_is_a_resume() -> None:
    trace = trace_of(CORPUS["generator"])
    assert "bc:gen:yield" in trace.hits
    assert "bc:gen:resume" in trace.hits
    assert "bc:gen:yield_from" in trace.hits
    assert "bc:gen:send" in trace.hits


def test_bookkeeping_is_not_a_construct() -> None:
    """Slot traffic is in the table as `None`, so it never trips the catch-all."""
    trace = trace_of(CORPUS["values_and_arith"])
    assert trace.outside_targets() == []


def test_an_unmapped_instruction_reports_the_catch_all() -> None:
    from bytecode.trace import label_for_op

    assert label_for_op("DUP") is None
    assert label_for_op("SOMETHING_NEW") == "bc:op:SOMETHING_NEW"


# ---------------------------------------------------------------------------
# Tracing must not change what the program does
# ---------------------------------------------------------------------------

UNCHANGED = {
    "math": "fn main() -> i64 { let a = 2; let b = 3; println(a * b + 1); a * b }",
    "defer": (
        'fn f() -> i64 { defer println("bye"); 7 }\n'
        "fn main() -> i64 { println(f()); 0 }"
    ),
    "generator": (
        "fn c() -> Iterator<i64> { yield 1; yield 2; }\n"
        "fn main() -> i64 { let it = c(); println(it.resume()); it.send(0); 0 }"
    ),
}


@pytest.mark.parametrize("case", sorted(UNCHANGED))
def test_tracing_changes_nothing_a_program_can_see(case: str) -> None:
    source = UNCHANGED[case]

    plain_out: list[str] = []
    plain = compile_source(source, stdout=plain_out.append)
    plain_value = plain["main"]()

    traced_out: list[str] = []
    traced = compile_source(source, trace=Trace(), stdout=traced_out.append)
    traced_value = traced["main"]()

    assert "".join(plain_out) == "".join(traced_out)
    assert plain_value == traced_value


def test_the_instruction_stream_is_identical_with_tracing_on() -> None:
    """No TRACE_LABEL instruction is inserted: labels come from what runs."""
    source = CORPUS["defer_on_both_exits"]
    plain = compile_source(source)["__bytecode__"]
    traced = compile_source(source, trace=Trace())["__bytecode__"]
    assert [repr(i) for i in plain.functions["main"].code] == [
        repr(i) for i in traced.functions["main"].code
    ]
    assert [repr(i) for i in plain.functions["h"].code] == [
        repr(i) for i in traced.functions["h"].code
    ]


def test_a_program_without_tracing_has_no_sink() -> None:
    ns = compile_source("fn main() -> i64 { 1 }")
    assert ns["__vm__"].trace is None


# ---------------------------------------------------------------------------
# The ledger
# ---------------------------------------------------------------------------


def test_the_ledger_reports_coverage_against_the_targets(tmp_path) -> None:
    from bytecode.trace import Ledger

    trace = trace_of(CORPUS["values_and_arith"])
    ledger = Ledger(path=tmp_path / "coverage-bytecode.json").merge(trace)
    body = ledger.as_dict()
    assert body["targets"] == list(TARGETS)
    assert set(body["hits"]) == trace.hits
    assert 0 < body["coverage"] <= 1
    assert set(body["missing"]) == set(TARGETS) - trace.hits


def test_the_ledger_merges_across_runs_and_survives_a_reload(tmp_path) -> None:
    from bytecode.trace import Ledger

    path = tmp_path / "coverage-bytecode.json"
    first = trace_of(CORPUS["values_and_arith"])
    Ledger(path=path).merge(first).save()

    second = trace_of(CORPUS["generator"])
    saved = Ledger(path=path).load().merge(second).save()
    body = json.loads(saved.read_text())

    assert set(body["hits"]) == first.hits | second.hits
    # The file is stable: same content read back gives the same body.
    assert json.loads(path.read_text()) == body


def test_a_broken_ledger_file_is_ignored_not_fatal(tmp_path) -> None:
    from bytecode.trace import Ledger

    path = tmp_path / "coverage-bytecode.json"
    path.write_text("{not json")
    ledger = Ledger(path=path).load()
    assert ledger.hits == set()


def test_the_corpus_runner_skips_refused_programs(tmp_path) -> None:
    """A corpus is full of programs this phase does not model: no labels, no stop."""
    from bytecode.trace import corpus

    good = tmp_path / "good.poly"
    good.write_text("fn main() -> i64 { let p = P { x: 1 }; 0 }\nstruct P { x: i64 }")
    bad = tmp_path / "bad.poly"
    bad.write_text("fn main() -> i64 { match 1 { 1 => 1, _ => 0 } }")

    trace = corpus([good, bad])
    assert "bc:value:struct" in trace.hits
    assert trace.outside_targets() == []


# ---------------------------------------------------------------------------
# The runner
# ---------------------------------------------------------------------------


def test_the_runner_reports_and_writes_the_ledger(tmp_path) -> None:
    program = tmp_path / "prog.poly"
    program.write_text(CORPUS["closure"])
    cache = tmp_path / "coverage-bytecode.json"

    done = subprocess.run(
        [sys.executable, "-m", "bytecode.trace", str(program), "--cache", str(cache)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    assert "coverage:" in done.stderr
    assert "bc:closure:make" in json.loads(cache.read_text())["hits"]


def test_the_runner_can_skip_the_ledger(tmp_path) -> None:
    program = tmp_path / "prog.poly"
    program.write_text(CORPUS["closure"])
    done = subprocess.run(
        [sys.executable, "-m", "bytecode.trace", str(program), "--no-cache", "--json"],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
    )
    assert done.returncode == 0, done.stderr
    body = json.loads(done.stdout)
    assert "bc:closure:capture" in body["hits"]
