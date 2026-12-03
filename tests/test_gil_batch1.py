"""Batch 1: GIL state and transition robustness."""

from __future__ import annotations

import pytest

from backends.rust import gil
from compiler.frontend.errors import PolyglotError


def test_detach_attach_model_accepts_both_spellings() -> None:
    result = gil.rsg_gil_state_detach_attach(["detach", "attach"])
    assert result["state"] == "held"
    assert result["detach_count"] == 1
    assert result["attach_count"] == 1
    assert result["balanced"] is True


def test_detach_attach_model_rejects_attach_while_held() -> None:
    with pytest.raises(PolyglotError) as error:
        gil.rsg_gil_state_detach_attach(["attach"])
    assert error.value.code == "E003"


def test_detach_attach_model_keeps_allow_threads_aliases() -> None:
    result = gil.rsg_gil_state_detach_attach(["release", "acquire"])
    assert result["detach_count"] == 0
    assert result["attach_count"] == 0
    assert result["balanced"] is True


def test_transition_graph_is_static_and_balanced() -> None:
    graph = gil.rsg_gil_transition_graph()
    assert graph["nodes"] == ("held", "released")
    assert graph["start"] == "held"
    assert graph["balanced_end"] == "held"


def test_transition_graph_names_release_and_acquire_edges() -> None:
    graph = gil.rsg_gil_transition_graph()
    assert graph["edges"][0]["from"] == "held"
    assert "detach" in graph["edges"][0]["via"]
    assert "attach" in graph["edges"][1]["via"]


def test_transition_graph_has_no_released_to_released_edge() -> None:
    graph = gil.rsg_gil_transition_graph()
    assert all(edge["from"] != edge["to"] for edge in graph["edges"])


def test_nesting_check_accepts_flat_release() -> None:
    result = gil.rsg_gil_nesting_check("py.allow_threads(|| {\n    work();\n});")
    assert result["safe"] is True
    assert result["allow_threads_calls"] == 1


def test_nesting_check_rejects_with_gil_inside_allow_threads() -> None:
    with pytest.raises(PolyglotError) as error:
        gil.rsg_gil_nesting_check(
            "py.allow_threads(|| {\n    Python::with_gil(|py| f(py));\n});"
        )
    assert error.value.code == "E007"


def test_nesting_check_rejects_nested_allow_threads() -> None:
    with pytest.raises(PolyglotError) as error:
        gil.rsg_gil_nesting_check(
            "py.allow_threads(|| {\n    py.allow_threads(|| work());\n});"
        )
    assert error.value.code == "E007"
