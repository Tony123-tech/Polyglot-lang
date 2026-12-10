"""Region-GC placement rules (E018, SPEC 16)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from compiler.analysis.region_gc import (
    NOT_YET_ENFORCED,
    RegionViolation,
    check_region_gc,
    region_gc_violations,
)
from compiler.core.lexer import lex
from compiler.core.parser import parse

ROOT = Path(__file__).resolve().parent.parent


def _items(source: str):
    return parse(lex(source)).items


def _violations(source: str) -> list[RegionViolation]:
    return region_gc_violations(_items(source))


def _check(source: str) -> None:
    check_region_gc(_items(source))


# -- the type argument of Gc -------------------------------------------------


def test_a_borrow_as_the_payload_is_refused():
    violations = _violations("fn main() -> i64 { let bad: Gc<&i64> = Gc::new(4); 0 }\n")
    assert violations, "Gc<&i64> must be refused"
    assert violations[0].code == "E018"
    assert "Gc<&i64>" in violations[0].detail


def test_a_named_lifetime_as_the_payload_is_refused():
    violations = _violations("fn take(g: Gc<&'a i64>) -> i64 { 0 }\n")
    assert violations, "Gc<&'a i64> must be refused"
    assert "&'a i64" in violations[0].detail


def test_a_lifetime_argument_inside_the_payload_is_refused():
    violations = _violations("fn take(g: Gc<Node<'a>>) -> i64 { 0 }\n")
    assert violations, "Gc<Node<'a>> must be refused"
    assert "Node<'a>" in violations[0].detail


def test_a_borrow_nested_two_levels_down_is_refused():
    violations = _violations(
        "fn main() -> i64 { let b: Gc<Vec<&i64>> = Gc::new(0); 0 }\n"
    )
    assert violations, "Gc<Vec<&i64>> must be refused"
    assert "Vec<&i64>" in violations[0].detail


def test_an_owned_payload_is_accepted():
    _check("fn main() -> i64 { let g: Gc<i64> = Gc::new(1); 0 }\n")


# -- a struct that is a Gc payload ------------------------------------------


def test_a_payload_struct_with_a_borrow_field_is_refused():
    violations = _violations(
        "struct Node { next: &i64, v: i64 }\n"
        "fn main() -> i64 { let g: Gc<Node> = Gc::new(Node { next: &1, v: 2 }); 0 }\n"
    )
    assert violations
    assert "struct `Node`" in violations[0].detail
    assert "`next`" in violations[0].detail


def test_a_payload_struct_of_owned_gc_fields_is_accepted():
    _check(
        "struct Node { next: Gc<Node>, v: i64 }\n"
        "fn main() -> i64 {\n"
        "    let g = Gc::new(Node { next: Gc::new(Node { next: Gc::new(1), v: 0 }), v: 1 });\n"
        "    0\n"
        "}\n"
    )


def test_a_payload_enum_variant_with_a_borrow_is_refused():
    violations = _violations(
        "enum E { A(&i64), B }\n"
        "fn main() -> i64 { let g: Gc<E> = Gc::new(E::A(&1)); 0 }\n"
    )
    assert violations
    assert "enum `E`" in violations[0].detail


def test_a_plain_struct_may_still_hold_a_borrow():
    """The rule is about Collectable payloads, not about borrows in general."""
    _check(
        "struct Held { v: &i64 }\n"
        "fn main() -> i64 { let x = 1; let h = Held { v: &x }; 0 }\n"
    )


# -- a value stored inside a Gc ---------------------------------------------


def test_a_field_assignment_through_a_gc_handle_is_refused():
    violations = _violations(
        "struct Holder { v: i64 }\n"
        "fn main() -> i64 { let g = Gc::new(Holder { v: 0 }); let local = 3; g.v = &local; 0 }\n"
    )
    assert violations
    assert "assignment to field `v`" in violations[0].detail


def test_a_field_assignment_of_another_gc_borrow_is_refused():
    violations = _violations(
        "struct Holder { next: i64 }\n"
        "fn main() -> i64 {\n"
        "    let g = Gc::new(Holder { next: 0 });\n"
        "    let other = Gc::new(1);\n"
        "    g.next = &other;\n"
        "    0\n"
        "}\n"
    )
    assert violations
    assert "assignment to field `next`" in violations[0].detail


def test_a_struct_literal_inside_a_gc_with_a_borrow_is_refused():
    violations = _violations(
        "struct Holder { v: i64 }\n"
        "fn main() -> i64 { let local = 2; let g = Gc::new(Holder { v: &local }); 0 }\n"
    )
    assert violations


def test_a_borrow_kept_in_a_local_binding_is_accepted():
    _check("fn main() -> i64 { let g = Gc::new(1); let r = &g; 0 }\n")


# -- what the pass cannot see yet -------------------------------------------


def test_the_unchecked_rows_are_named():
    assert set(NOT_YET_ENFORCED) == {"A1", "N5", "N6"}
    assert "signature" in NOT_YET_ENFORCED["N5"]
    assert "closure" in NOT_YET_ENFORCED["N6"]
    assert "alias" in NOT_YET_ENFORCED["A1"]


def test_a_borrow_returned_by_a_method_is_not_caught_here():
    """N5 stays unchecked: the callee's signature is not in the tree."""
    _check(
        "struct Node { v: i64 }\n"
        "fn main() -> i64 {\n"
        "    let g = Gc::new(Node { v: 0 });\n"
        "    let other = Gc::new(Node { v: 1 });\n"
        "    g.next = other.peek();\n"
        "    0\n"
        "}\n"
    )


# -- the diagnostic itself --------------------------------------------------


def test_the_message_names_the_spec_and_the_way_out():
    violations = _violations("fn main() -> i64 { let bad: Gc<&i64> = Gc::new(4); 0 }\n")
    text = violations[0].format()
    assert text.startswith("error[E018]")
    assert "SPEC 16.3" in text
    assert "owned" in text
    assert "at: line 1" in text


# -- end to end --------------------------------------------------------------


def _run_cli(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "api.cli", *args],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )


def test_check_reports_e018_for_a_misplaced_borrow(tmp_path: Path):
    file = tmp_path / "bad.poly"
    file.write_text(
        "struct Node { next: &i64, v: i64 }\n"
        "fn main() -> i64 { let g: Gc<Node> = Gc::new(Node { next: &1, v: 2 }); 0 }\n",
        encoding="utf-8",
    )
    result = _run_cli("check", str(file))
    assert result.returncode == 1
    assert "error[E018]" in result.stderr


def test_check_refuses_a_well_placed_gc_program_by_name(tmp_path: Path):
    """Placement is checked first; lowering is refused next, and says why."""
    file = tmp_path / "ok.poly"
    file.write_text(
        "fn main() -> i64 { let g: Gc<i64> = Gc::new(1); 0 }\n", encoding="utf-8"
    )
    result = _run_cli("check", str(file))
    assert result.returncode == 1
    assert "error[E003]" in result.stderr
    assert "SPEC 16" in result.stderr
