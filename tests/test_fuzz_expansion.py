"""Growth checks: library seeds, new structural mutations and the C cache."""

from __future__ import annotations

import random

import pytest

from tools import fuzz_artifacts, fuzz_corpus, fuzz_driver, fuzz_oracles, fuzz_targets


def test_library_seeds_come_from_examples_and_the_stdlib():
    paths = fuzz_corpus.library_seed_paths(fuzz_driver.REPO)
    names = {path.name for path in paths}
    assert paths
    assert any(path.parts[-2] == "examples" for path in paths)
    assert len(names) >= 3


def test_library_tiers_only_keep_files_the_front_end_accepts():
    agreed, divergent = fuzz_corpus.library_tiers(fuzz_driver.REPO)
    assert agreed or divergent
    for path in agreed + divergent:
        assert path.is_file()


@pytest.mark.parametrize(
    "name",
    ("add_impl", "add_while_let", "add_iterator", "add_enum_match"),
)
def test_a_new_structural_mutation_parses_and_agrees(name):
    base = "fn main() -> i64 {\n    1\n}\n"
    text = fuzz_targets._apply_mutation(name, base, random.Random(11))
    assert fuzz_targets._parses(text)
    verdict = fuzz_oracles.evaluate(0, text, name="probe", feature="control_flow")
    assert verdict.status == "agree", verdict.detail


def test_the_c_cache_reuses_a_binary(tmp_path, monkeypatch):
    cc = fuzz_oracles._find_cc()
    if cc is None:
        pytest.skip("no C compiler")
    monkeypatch.setenv("POLYGLOT_FUZZ_CCACHE", str(tmp_path))
    text = "#include <stdio.h>\nint main(void) { return 0; }\n"
    first, failure = fuzz_oracles._cc_build([cc, "-std=gnu11", "-w"], text)
    assert first is not None, failure
    assert first.is_file()

    def no_second_build(*args, **kwargs):  # pragma: no cover - the hit is the point
        raise AssertionError("the cache hit still ran the compiler")

    monkeypatch.setattr(fuzz_oracles.subprocess, "run", no_second_build)
    second, failure = fuzz_oracles._cc_build([cc, "-std=gnu11", "-w"], text)
    assert second == first
    assert failure == ""


def test_artifact_candidates_keep_a_program_the_predicate_needs():
    source = "fn main() -> i64 {\n    let a = 1;\n    let b = 2;\n    a + b\n}\n"
    reduced = fuzz_artifacts.minimize(source, lambda text: "fn main" in text)
    assert "fn main" in reduced
    assert "let a" not in reduced
