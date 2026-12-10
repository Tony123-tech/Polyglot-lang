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
import io
import json
from pathlib import Path

import pytest

from backends.registry import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import ParseError, parse
from compiler.frontend import lexing, parsing
from compiler.frontend.errors import PolyglotError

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


def _run(source: str) -> list[str]:
    namespace = get_backend("python", trusted=True).compile(parse(lex(source)))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        namespace["main"]()
    return [line for line in out.getvalue().splitlines() if line.strip()]


def _probe(expression: str) -> object:
    names = {"parsing": parsing, "lexing": lexing, "len": len}
    return eval(expression, {"__builtins__": {}}, names)  # pylint: disable=eval-used


def _code_of(error: BaseException) -> str | None:
    return getattr(error, "code", None)


@pytest.mark.parametrize("case", _params())
def test_generated_case(case: dict) -> None:
    expectation = case["expectation"]
    if case["kind"] == "program":
        source = (ROOT / case["file"]).read_text(encoding="utf-8")
        if "error" in expectation:
            with pytest.raises((ParseError, PolyglotError)) as caught:
                _run(source)
            assert _code_of(caught.value) == expectation["error"]
        else:
            assert _run(source) == expectation["stdout"]
        return

    expression = case["expr"]
    if "error" in expectation:
        with pytest.raises((ParseError, PolyglotError)) as caught:
            _probe(expression)
        assert _code_of(caught.value) == expectation["error"]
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
