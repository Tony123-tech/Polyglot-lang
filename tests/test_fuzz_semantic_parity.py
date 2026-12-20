"""The shared Python lane refuses programs the reference type checker rejects.

The fuzzer reported these as `false_diag`: the reference refused an invalid
program while the lane happily ran it. Now both refuse, and the oracle records
the program as refused by the front end rather than as a lane gap, so the cases
no longer count as a backend divergence.
"""

from tools import fuzz_oracles


def test_immutable_assignment_is_refused_before_execution():
    source = (
        "fn main() -> i64 {\n    let total = 3;\n    total = total + 1;\n    total\n}"
    )
    verdict = fuzz_oracles.evaluate(0, source)
    assert verdict.status == "refused_by_front_end"
    assert "immutable binding `total`" in verdict.detail


def test_option_member_access_without_question_mark_is_refused():
    source = (
        "struct Point { x: i64 }\n"
        "fn make() -> Option<Point> { Some(Point { x: 1 }) }\n"
        "fn main() -> i64 {\n"
        "    let p = make();\n"
        "    let x = p.x;\n"
        "    x\n"
        "}"
    )
    verdict = fuzz_oracles.evaluate(0, source)
    assert verdict.status == "refused_by_front_end"
    assert "`Option` member access" in verdict.detail
