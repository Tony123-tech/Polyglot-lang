"""Property tests: two lanes must agree on any program that parses.

The in-house campaign (:mod:`tools.fast_fuzz`) draws cases from a fixed set of
seeds and a fixed set of mutations.  That makes it a good *regression* sweep and
a weak search: a program no mutation produces is never seen.  Hypothesis is the
other half — it draws from a strategy and then shrinks a failure to the smallest
example that still fails, which is exactly what a person wants at the end of a
bug report.

Every property here ends in the same assertion: :func:`_agrees` runs the
reference lane and the Python lane over one program through
``tools.fuzz_oracles`` and fails unless they agree.  A failure records its own
case directory, so it replays through ``tools/fast_fuzz.py --replay`` like any
other candidate.

The properties are cheap enough for a plain ``pytest`` run (a couple of dozen
examples each).  ``tools/fuzz_engines.py hypothesis`` raises that to hundreds
and turns on the example database.
"""

from __future__ import annotations

import pytest

hypothesis = pytest.importorskip("hypothesis")

from hypothesis import given
from hypothesis import strategies as st

from tools import fuzz_engines, fuzz_targets

pytestmark = pytest.mark.fuzz_property

# The reference lane is imported before the first case runs: an SIGALRM that
# lands inside ``import asyncio`` leaves a half-initialised module behind, and
# the oracle does use a short alarm.  Importing it here costs one import and
# removes a class of flake that looks like a compiler bug.
from backends import get_backend

get_backend("python", trusted=True)


_ALLOW = fuzz_engines.load_allow()


def _agrees(source: str, *, name: str, feature: str, index: int = 0) -> None:
    """Assert that the two lanes agree on ``source``, recording the case.

    A drift the campaign already knows about (``tools/fuzz_allow.json``) is not
    a property violation: the file exists so a documented disagreement does not
    turn every sweep red.
    """
    verdict = fuzz_engines.evaluate(source, name=name, feature=feature, index=index)
    if verdict.status == "candidate" and not fuzz_engines.allowed(verdict, _ALLOW):
        directory = fuzz_engines.record(
            "hypothesis",
            source,
            verdict,
            artifacts=fuzz_engines.BUILD,
            name=name,
            feature=feature,
            index=index,
        )
        pytest.fail(
            f"{verdict.kind}: {verdict.detail}\nrecorded at {directory}\n{source}",
            pytrace=False,
        )


# ---------------------------------------------------------------------------
# The generator's own decisions
# ---------------------------------------------------------------------------


@given(
    seed=st.integers(min_value=0, max_value=2**31 - 1),
    index=st.integers(min_value=0, max_value=4000),
)
def test_a_generated_program_agrees(seed: int, index: int) -> None:
    """Whatever ``fuzz_targets.generate_case`` produces must agree.

    Hypothesis's job here is coverage of the generator's decision space: it
    explores the (seed, index) pairs the campaign's own sequential loop would
    reach only after thousands of draws, and it shrinks a failing pair to a
    reproducible one.
    """
    case = fuzz_targets.generate_case(seed, index)
    _agrees(case.source, name=case.name, feature=case.feature, index=index)


# ---------------------------------------------------------------------------
# Arithmetic, shrunk to the smallest expression that disagrees
# ---------------------------------------------------------------------------

_ATOM = st.integers(min_value=-9, max_value=9).map(str)


def _arithmetic() -> st.SearchStrategy[str]:
    """A recursive ``i64`` expression, shrunk by structure."""
    return st.recursive(
        _ATOM,
        lambda children: st.one_of(
            st.builds(lambda a: f"(-{a})", children),
            st.builds(lambda a, b: f"({a} + {b})", children, children),
            st.builds(lambda a, b: f"({a} - {b})", children, children),
            st.builds(lambda a, b: f"({a} * {b})", children, children),
            # Division and remainder by zero are a runtime panic in one lane and
            # a different panic in the other; they are their own property, so
            # this one only divides by a non-zero constant offset.
            st.builds(lambda a, b: f"({a} / (({b}).abs() + 1))", children, children),
            st.builds(lambda a, b: f"({a} % (({b}).abs() + 1))", children, children),
            st.builds(
                lambda cond, a, b: f"(if {cond} {a} else {b})",
                st.booleans(),
                children,
                children,
            ),
        ),
    )


@given(expressions=st.lists(_arithmetic(), min_size=1, max_size=5))
def test_arithmetic_agrees(expressions: list[str]) -> None:
    """Two lanes must compute the same number, including overflow paths."""
    lines = ["fn main() -> i64 {", "    let mut acc: i64 = 0;"]
    for number, expression in enumerate(expressions):
        lines.append(f"    let v{number}: i64 = {expression};")
        lines.append(f'    println!("v{number}={{}}", v{number});')
        lines.append(f"    acc = acc + v{number};")
    lines.append("    acc")
    lines.append("}")
    _agrees("\n".join(lines) + "\n", name="hypothesis-arithmetic", feature="arithmetic")


# ---------------------------------------------------------------------------
# Strings, escapes and format holes
# ---------------------------------------------------------------------------

_TEXT = st.text(
    alphabet=st.characters(
        blacklist_categories=("Cs",),
        blacklist_characters='\\"{}\n\r\t\0',
    ),
    max_size=6,
)


@given(left=_TEXT, right=_TEXT, number=st.integers(-99, 99))
def test_formatting_agrees(left: str, right: str, number: int) -> None:
    """The two lanes must print the same line for the same format string.

    The alphabet excludes the characters whose handling is a language decision
    rather than a lane decision — a backslash, a quote, a brace, a newline —
    and those are covered by their own cases in ``tests/test_strings.py``;
    mixing them in here would turn every escape bug into the same failure.
    """
    source = (
        "fn main() -> i64 {\n"
        f'    println!("[{left}] [{right}] {number}");\n'
        f'    println!("{{{number}}}-{{{number}}}");\n'
        "    0\n"
        "}\n"
    )
    _agrees(source, name="hypothesis-format", feature="string")
