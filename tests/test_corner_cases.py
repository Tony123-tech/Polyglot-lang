"""Corner cases expanded from the bug records in NOTES.md.

`tools/corner_cases.py` writes `tests/cases/bug/manifest.json` from the
`<!-- BUG: ... -->` blocks, and this module executes every case. A case from a
`Fixed: true` record is a regression and must pass; a case from an unfixed
record is a known failure and is marked `xfail(strict=False)`, so it neither
passes silently nor blocks the suite.

The point is that nobody has to copy an incident into a test by hand: the
record is the test, and `make corner-cases --check` fails when the two drift
apart.
"""

from __future__ import annotations

import contextlib
import importlib
import io
import json
from pathlib import Path

import pytest

from backends.registry import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "tests" / "cases" / "bug" / "manifest.json"


def _cases() -> list[dict]:
    if not MANIFEST.is_file():
        return []
    return json.loads(MANIFEST.read_text(encoding="utf-8"))["cases"]


def _params() -> list[pytest.param]:
    params: list[pytest.param] = []
    for case in _cases():
        marks = []
        if case["expectation"].get("known_failure"):
            marks.append(pytest.mark.known_failure)
            marks.append(
                pytest.mark.xfail(
                    reason=f"{case['bug']} is recorded as unfixed; the case is kept as a known failure",
                    strict=False,
                )
            )
        params.append(pytest.param(case, id=case["id"], marks=marks))
    return params


def _precheck(program: object) -> None:
    """Apply the gate `polyglot run` and `polyglot check` share before a backend.

    Without it a case that the product refuses (`int()` of a `Vec`, a condition
    that is not a `bool`) reaches the translator and fails with a host
    `TypeError`, so the case cannot pin the diagnostic code the user actually
    sees.
    """
    from compiler.types.framework import typecheck_assignment_diagnostics
    from runtime.diagnostics import PillarError

    for diagnostic in typecheck_assignment_diagnostics(program):  # type: ignore[arg-type]
        raise PillarError(
            "E003",
            diagnostic.message,
            reason=diagnostic.message,
            line=diagnostic.line,
            col=diagnostic.col,
        )


def _run(source: str) -> list[str]:
    program = parse(lex(source))
    _precheck(program)
    namespace = get_backend("python", trusted=True).compile(program)
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        namespace["main"]()
    return [line for line in out.getvalue().splitlines() if line.strip()]


def _probe(expression: str) -> object:
    """Evaluate a probe against exactly the namespaces the generator published."""
    from tools.corner_cases import PROBE_MODULES

    names: dict[str, object] = {"len": len}
    for alias, dotted in PROBE_MODULES.items():
        names[alias] = importlib.import_module(dotted)
    return eval(expression, {"__builtins__": {}}, names)  # pylint: disable=eval-used  # test-only


def _code_of(error: BaseException) -> str | None:
    return getattr(error, "code", None)


@pytest.mark.parametrize("case", _params())
def test_generated_case(case: dict) -> None:
    expectation = case["expectation"]
    if case["kind"] == "program":
        source = (ROOT / case["file"]).read_text(encoding="utf-8")
        if "error" in expectation:
            # A refusal may be raised by the parser, the front-end checker or a
            # backend pass; what the case pins down is the code on the failure.
            with pytest.raises(Exception) as caught:
                _run(source)
            assert _code_of(caught.value) == expectation["error"], str(caught.value)
        else:
            assert _run(source) == expectation["stdout"]
        return

    expression = case["expr"]
    if "error" in expectation:
        with pytest.raises(Exception) as caught:
            _probe(expression)
        assert _code_of(caught.value) == expectation["error"], str(caught.value)
        return
    assert _probe(expression) == expectation["value"]


def test_the_manifest_matches_a_fresh_expansion() -> None:
    """`make corner-cases-check` is this assertion, one level up."""
    from tools import corner_cases

    assert corner_cases.main(["--check"]) == 0


def test_the_manifest_covers_every_record_template() -> None:
    """A record naming a template with no case is a silent loss of coverage."""
    from tools import bug_index

    records, findings = bug_index.load(ROOT / "NOTES.md")
    assert findings == []
    covered = {(case["bug"], case["template"]) for case in _cases()}
    named = {
        (record.id, template) for record in records for template in record.templates()
    }
    assert named <= covered, f"no case for {sorted(named - covered)}"

    unfixed = {record.id for record in records if record.fields.get("Fixed") != "true"}
    for case in _cases():
        expected = case["bug"] in unfixed and not case.get("control")
        assert case["expectation"].get("known_failure") is expected, case["id"]


def test_every_record_either_generates_cases_or_says_why() -> None:
    """A gap in the index is a sentence, never a silence.

    `Gen-template: none` requires `Template-note`, so a record with no cases
    carries the reason a case cannot exist. This test holds the other half: a
    record that names a template really did produce at least one case.
    """
    from tools import bug_index

    records, findings = bug_index.load(ROOT / "NOTES.md")
    assert findings == []
    counts: dict[str, int] = {}
    for case in _cases():
        counts[case["bug"]] = counts.get(case["bug"], 0) + 1
    for record in records:
        templates = record.fields.get("Gen-template", "none")
        if templates == "none":
            assert record.fields.get("Template-note"), record.id
        else:
            assert counts.get(record.id, 0) > 0, f"{record.id} names {templates}"


def test_probe_namespaces_are_importable() -> None:
    """A probe may only use names the generator publishes, and they must import."""
    from tools.corner_cases import PROBE_MODULES

    for alias, dotted in PROBE_MODULES.items():
        module = importlib.import_module(dotted)
        assert module is not None, alias


def test_the_report_counts_every_record() -> None:
    """`--report` is the human view of the same ledger the tests check."""
    from tools import bug_index, corner_cases

    records, findings = bug_index.load(ROOT / "NOTES.md")
    assert findings == []
    cases, problems = corner_cases.expand(records)
    assert problems == []
    rows = corner_cases.coverage(records, cases)
    assert len(rows) == len(records)
    assert sum(count for _b, _t, count, _n in rows) == len(cases)
