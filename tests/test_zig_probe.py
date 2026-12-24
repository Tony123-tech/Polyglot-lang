"""The probe's comparison rule, tested without a Zig toolchain.

`tools/zig_probe.py` builds real Zig and compares it to the Python lane, which
needs `zig` on PATH and seconds per case. The rule that decides "same program"
is pure, so it is pinned here: a trailing newline is not a difference, and
anything else is.
"""

from __future__ import annotations

import pytest

from tools import zig_probe


def test_a_trailing_newline_is_not_a_difference():
    probe = zig_probe.compare(0, "p", "3\n", "3")
    assert probe.verdict == "agree"
    assert probe.agrees


def test_extra_output_is_a_mismatch():
    probe = zig_probe.compare(1, "p", "3\n", "3\n4\n")
    assert probe.verdict == "mismatch"
    assert not probe.agrees


def test_inner_newlines_still_count():
    probe = zig_probe.compare(2, "p", "a\nb\n", "a\nc\n")
    assert probe.verdict == "mismatch"


def test_the_report_names_every_disagreement_but_no_agreement():
    report = zig_probe.Report()
    report.probes.append(zig_probe.compare(0, "a", "1\n", "1\n"))
    report.probes.append(zig_probe.compare(1, "b", "2\n", "3\n"))
    text = "\n".join(report.lines())
    assert "agree 1" in text
    assert "case 1 (b): mismatch" in text
    assert "case 0" not in text


def test_the_report_counts_each_verdict():
    report = zig_probe.Report(
        probes=[
            zig_probe.Probe(0, "a", "agree"),
            zig_probe.Probe(1, "b", "zig_refused"),
            zig_probe.Probe(2, "c", "zig_refused"),
        ]
    )
    assert report.count("zig_refused") == 2
    assert report.count("mismatch") == 0
    assert "2 case(s)" not in "\n".join(report.lines())


def test_a_main_value_is_printed_the_way_the_lanes_print_it():
    """`main() -> i64` prints its value, so the Python side has to show it too."""
    stdout, problem = zig_probe.python_stdout("fn main() -> i64 {\n    7\n}\n")
    assert problem == ""
    assert stdout.rstrip("\n") == "7"


@pytest.mark.parametrize("value", ["7", "0", "-1"])
def test_the_printed_value_follows_the_lane(value: str):
    stdout, problem = zig_probe.python_stdout(f"fn main() -> i64 {{\n    {value}\n}}\n")
    assert problem == ""
    assert stdout.rstrip("\n") == value
