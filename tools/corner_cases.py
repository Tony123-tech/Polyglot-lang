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


TEMPLATES: dict[str, Callable[[bug_index.Record], list[Case]]] = {
    "scope_let_chain": _scope_let_chain,
    "scope_struct_literal": _scope_struct_literal,
    "scope_empty": _scope_empty,
    "host_type_associated_fn": _host_type_associated_fn,
    "stmt_kind_defer": _stmt_kind_defer,
    "token_span_literal": _token_span_literal,
    "group_mismatch": _group_mismatch,
    "struct_body_anchor": _struct_body_anchor,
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
            cases.extend(maker(record))

    for name in sorted(set(TEMPLATES) - named):
        problems.append(f"template {name!r} is implemented but no record names it")
    return cases, problems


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
