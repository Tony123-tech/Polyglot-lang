"""Hypothesis property tests for the bundled ``std:algo`` module.

These tests import Hypothesis directly instead of skipping when it is absent:
it is a ``dev`` dependency, so CI and a local ``.[dev]`` install run them and
a missing package is a collection error rather than a silent skip.
"""

from __future__ import annotations

import bisect
import itertools
from pathlib import Path

import pytest
from hypothesis import given
from hypothesis import strategies as st

from backends.python.translator import compile_rust
from compiler.core.include_expander import load_program

VALUES = st.lists(st.integers(min_value=-1000, max_value=1000), max_size=20)
NON_NEGATIVE = st.integers(min_value=0, max_value=50)


@pytest.fixture(scope="module")
def algo(tmp_path_factory: pytest.TempPathFactory) -> dict:
    root = tmp_path_factory.mktemp("algo_properties")
    path = root / "algo_probe.poly"
    path.write_text('include!("std:algo");\nfn main() -> i64 { 0 }\n', encoding="utf-8")
    return compile_rust(load_program(path))


@given(VALUES)
def test_every_sort_matches_python_sorted_and_keeps_input(
    algo: dict, values: list[int]
) -> None:
    original = list(values)
    expected = sorted(values)
    for name in ("bubble_sort", "insertion_sort", "selection_sort", "sort"):
        assert algo[name](list(values)) == expected, name
    assert values == original


@given(VALUES)
def test_is_sorted_and_linear_search_match_the_model(
    algo: dict, values: list[int]
) -> None:
    assert algo["is_sorted"](list(values)) is (
        all(a <= b for a, b in itertools.pairwise(values))
    )
    target = values[0] if values else 7
    expected_index = values.index(target) if target in values else None
    linear = algo["linear_search"](list(values), target)
    signed = algo["find_index"](list(values), target)
    if expected_index is None:
        assert linear.is_none() and signed.is_none()
    else:
        assert linear.unwrap() == expected_index
        assert signed.unwrap() == expected_index


@given(VALUES)
def test_binary_search_agrees_with_sorted_values(algo: dict, values: list[int]) -> None:
    ordered = sorted(values)
    target = ordered[0] if ordered else 0
    found = algo["binary_search"](list(ordered), target)
    checked = algo["binary_search_checked"](list(ordered), target)
    if target in ordered:
        assert found.is_some() and ordered[found.unwrap()] == target
        assert checked.is_some() and ordered[checked.unwrap()] == target
    else:
        assert found.is_none() and checked.is_none()

    unsorted = [2, 1] if values == [1, 2] else [1, 2]
    if unsorted != sorted(unsorted):
        assert algo["binary_search_checked"](unsorted, 1).is_none()


@given(VALUES, VALUES, NON_NEGATIVE)
def test_set_like_helpers_match_the_model(
    algo: dict, left: list[int], right: list[int], amount: int
) -> None:
    values = sorted(left)
    assert algo["unique"](list(right)) == sorted(set(right))
    assert algo["dedup_preserve"](list(right)) == list(dict.fromkeys(right))
    assert algo["reverse_values"](list(right)) == list(reversed(right))
    assert algo["merge_sorted"](list(values), sorted(right)) == sorted(left + right)
    assert algo["rotate_left"](list(right), amount) == (
        right[amount % len(right) :] + right[: amount % len(right)] if right else []
    )
    assert algo["rotate_right"](list(right), amount) == (
        right[-(amount % len(right)) :] + right[: -(amount % len(right))]
        if right and amount % len(right)
        else right
    )


@given(VALUES)
def test_bounds_and_slices_match_bisect(algo: dict, values: list[int]) -> None:
    ordered = sorted(values)
    target = ordered[len(ordered) // 2] if ordered else 0
    assert algo["lower_bound"](list(ordered), target) == bisect.bisect_left(
        ordered, target
    )
    assert algo["upper_bound"](list(ordered), target) == bisect.bisect_right(
        ordered, target
    )
    count = len(values) // 2
    assert algo["take_values"](list(values), count) == values[:count]
    assert algo["drop_values"](list(values), count) == values[count:]


@given(VALUES, st.integers(min_value=-1000, max_value=1000))
def test_pivot_partition_and_counting_match_the_model(
    algo: dict, values: list[int], pivot: int
) -> None:
    below, at_or_above = algo["partition"](list(values), pivot)
    assert below == [value for value in values if value < pivot]
    assert at_or_above == [value for value in values if value >= pivot]
    assert algo["count_occurrences"](list(values), pivot) == values.count(pivot)
    assert algo["all_equal"](list(values)) is (len(set(values)) <= 1)
    assert algo["count_even"](list(values)) == sum(
        1 for value in values if value % 2 == 0
    )
    assert algo["sum_squares"](list(values)) == sum(value * value for value in values)

    if values:
        assert algo["max_value"](list(values)).unwrap() == max(values)
        assert algo["min_value"](list(values)).unwrap() == min(values)
        max_index = algo["index_of_max"](list(values)).unwrap()
        min_index = algo["index_of_min"](list(values)).unwrap()
        assert values[max_index] == max(values)
        assert values[min_index] == min(values)
        prefix_max: list[int] = []
        running = values[0]
        for value in values:
            running = max(running, value)
            prefix_max.append(running)
        assert algo["running_max"](list(values)) == prefix_max
    else:
        assert algo["max_value"]([]).is_none()
        assert algo["min_value"]([]).is_none()
        assert algo["index_of_max"]([]).is_none()
        assert algo["index_of_min"]([]).is_none()
        assert algo["running_max"]([]) == []


@given(VALUES, st.integers(min_value=0, max_value=10))
def test_chunk_sum_and_sum_match_the_model(
    algo: dict, values: list[int], size: int
) -> None:
    if size == 0:
        assert algo["chunk_sum"](list(values), 0) == []
    else:
        expected = [
            sum(values[start : start + size]) for start in range(0, len(values), size)
        ]
        assert algo["chunk_sum"](list(values), size) == expected
    assert algo["sum"](list(values)) == sum(values)


def test_property_module_does_not_skip_when_hypothesis_is_installed() -> None:
    import hypothesis

    assert Path(hypothesis.__file__).exists()
