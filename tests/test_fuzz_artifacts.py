"""Artifacts have to work when the fuzzer is not running.

That means: a manifest that carries the hashes and the mutation list, logs for
both sides, a `reproduce.sh` that is executable and names the same program, and
a minimizer that strips lines while the predicate keeps failing.
"""

from __future__ import annotations

import json

from tools import fuzz_artifacts, fuzz_corpus, fuzz_state, fuzz_targets


def test_minimize_keeps_the_lines_the_failure_needs():
    source = (
        "fn unused() -> i64 { 1 }\n"
        "fn also_unused() -> i64 { 2 }\n"
        "fn main() -> i64 {\n"
        "    let a = 3;\n"
        "    panic_like();\n"
        "    a\n"
        "}"
    )
    reduced = fuzz_artifacts.minimize(source, lambda text: "panic_like" in text)
    assert "panic_like" in reduced
    assert "unused" not in reduced
    assert len(reduced.splitlines()) < len(source.splitlines())


def test_minimize_gives_up_when_the_predicate_never_holds():
    source = "fn main() -> i64 { 1 }"
    assert fuzz_artifacts.minimize(source, lambda text: False) == source


def test_minimize_shrinks_a_number_literal():
    source = "fn main() -> i64 {\n    let x = 12345;\n    boom(x);\n    x\n}"
    reduced = fuzz_artifacts.minimize(
        source, lambda text: "boom" in text and "12345" in text
    )
    assert "12345" in reduced  # the predicate demands it, so it must survive


def test_write_case_leaves_a_replayable_directory(tmp_path):
    verdict = {
        "status": "candidate",
        "kind": "value_mismatch",
        "layer": 1,
        "detail": "lane stdout='3' reference stdout='4'",
        "origin": ["python:expr_chain"],
        "extra": {},
        "lane": {"kind": "ok", "stdout": "3\n", "value": "3"},
        "reference": {"kind": "ok", "stdout": "4\n", "value": "4"},
    }
    record = fuzz_artifacts.Case(
        fingerprint="aaaa1111bbbb",
        kind="value_mismatch",
        name="chains",
        feature="optional_chain",
        index=7,
        mutations=("numbers",),
        compiler_hash="c0ffee",
        targets_hash="beef",
        run=3,
    )
    directory = tmp_path / "case"
    fuzz_artifacts.write_case(
        directory,
        "fn main() -> i64 { 1 }",
        verdict,
        record,
        minimized="fn main() -> i64 { 0 }",
    )
    manifest = json.loads((directory / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["fingerprint"] == "aaaa1111bbbb"
    assert manifest["compiler_hash"] == "c0ffee"
    assert manifest["mutations"] == ["numbers"]
    assert "3" in (directory / "lane.log").read_text(encoding="utf-8")
    assert (directory / "minimized.poly").exists()
    script = directory / "reproduce.sh"
    assert script.exists() and script.stat().st_mode & 0o111
    assert "minimized.poly" in script.read_text(encoding="utf-8")


def test_generated_cases_are_deterministic_and_keep_their_provenance():
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    first = fuzz_corpus.generate(11, cache, [])
    second = fuzz_corpus.generate(11, cache, [])
    assert first.source == second.source
    assert first.name == second.name
    assert first.feature == second.feature
    assert fuzz_targets._parses(first.source)


def test_harvested_seeds_are_mutated_on_the_window(tmp_path):
    cache = fuzz_state.Cache(compiler_hash="c", targets_hash="t")
    harvested = [fuzz_targets.SEEDS[1]]
    path = tmp_path / "seed.poly"
    path.write_text(harvested[0].source, encoding="utf-8")
    case = fuzz_corpus.generate(0, cache, [path])
    assert case.harvested is True
    assert case.feature == "harvested"
    assert fuzz_targets._parses(case.source)


def test_target_mode_uses_only_matching_seeds():
    from pathlib import Path

    repo = Path(__file__).resolve().parents[1]
    cases = fuzz_corpus.by_target(repo, "vec")
    assert cases
    assert all(
        any("vec" in part for part in (*case.expects, case.feature, case.name))
        for case in cases
    )


def test_the_minimizer_drops_a_chunk_of_lines():
    source = (
        "fn main() -> i64 {\n"
        "    let a = 1;\n"
        "    let b = 2;\n"
        "    let c = 3;\n"
        "    let bug = 4; // BUG\n"
        "    a + b + c + bug\n"
        "}\n"
    )
    reduced = fuzz_artifacts.minimize(source, lambda text: "BUG" in text)
    assert "BUG" in reduced
    assert "let a = 1" not in reduced


def test_the_minimizer_rewrites_an_expression():
    source = "fn main() -> i64 {\n    let x: i64 = 1 + 2 + 3;\n    x\n}\n"
    candidates = list(fuzz_artifacts._candidates(source))
    assert any("let x: i64 = 0;" in candidate for candidate in candidates)


def test_the_minimizer_can_split_one_line_of_statements():
    source = "fn main() -> i64 {\n    let a = 1; let b = 2;\n    a + b\n}\n"
    candidates = list(fuzz_artifacts._candidates(source))
    assert any(
        candidate.strip().splitlines()[1].strip() == "let b = 2;"
        for candidate in candidates
    )


def test_a_kind_name_survives_a_host_whose_flags_are_words(monkeypatch) -> None:
    """`redact_text` must not blank a kind name out of the artifact.

    The redactor removes environment *values*, and an environment that sets a
    flag to `false` (or a log level to `error`) made it remove every occurrence
    of that word: `manifest["kind"]` was written as `<redacted-env>_diag`, which
    no triage table can read.
    """
    monkeypatch.setenv("SOME_FLAG", "false")
    monkeypatch.setenv("LOG_LEVEL", "error")
    assert fuzz_artifacts.redact_text("false_diag") == "false_diag"
    assert fuzz_artifacts.redact_text("error") == "error"
    # A value that only looks like a secret is still removed.
    monkeypatch.setenv("API_KEY", "sk-live-0f3a9c")
    assert fuzz_artifacts.redact_text("key sk-live-0f3a9c") == "key <redacted-env>"


def test_the_fingerprint_ignores_layout_and_comments():
    """Two seeds that differ by a comment or a line break are one seed."""
    plain = "fn main() -> i64 {\n    let a = 1 + 2;\n    a\n}\n"
    noisy = (
        "fn main() -> i64 {\n"
        "    // the same seed, with a note\n"
        "    /* and a /* nested */ block */\n"
        "    let a = 1  +  2;\n"
        "\n"
        "    a\n"
        "}\n"
    )
    assert fuzz_artifacts.semantic_fingerprint(plain) == (
        fuzz_artifacts.semantic_fingerprint(noisy)
    )


def test_the_fingerprint_keeps_the_space_inside_a_literal():
    """`"a  b"` and `"a b"` are different programs, and must stay two seeds.

    The first version normalised whitespace over the finished text, which
    flattened the inside of every literal: a seed that printed `"a  b"` and one
    that printed `"a b"` collided, and the prune deleted one of them.
    """
    doubled = 'fn main() {\n    let s = "a  b";\n}\n'
    single = 'fn main() {\n    let s = "a b";\n}\n'
    assert fuzz_artifacts.semantic_fingerprint(doubled) != (
        fuzz_artifacts.semantic_fingerprint(single)
    )


def test_the_fingerprint_keeps_an_escaped_char_apart_from_a_space():
    """`'\n'` is one char, `' n'` is not even a valid literal: do not collide."""
    escaped = "fn main() {\n    let d = '\\n';\n}\n"
    spaced = "fn main() {\n    let d = ' n';\n}\n"
    assert fuzz_artifacts.semantic_fingerprint(escaped) != (
        fuzz_artifacts.semantic_fingerprint(spaced)
    )


def test_the_fingerprint_does_not_read_a_comment_inside_a_string():
    """`//` in a quoted string is data, and stripping it changes the program."""
    quoted = 'fn main() {\n    let s = "// not a comment";\n    1\n}\n'
    collapsed = 'fn main() {\n    let s = "// not a comment";   1\n}\n'
    stripped = 'fn main() {\n    let s = "";\n    1\n}\n'
    assert fuzz_artifacts.semantic_fingerprint(quoted) == (
        fuzz_artifacts.semantic_fingerprint(collapsed)
    )
    assert fuzz_artifacts.semantic_fingerprint(quoted) != (
        fuzz_artifacts.semantic_fingerprint(stripped)
    )


def test_prune_keeps_seeds_that_differ_only_inside_a_literal(tmp_path) -> None:
    """The regression the fingerprint exists to avoid: a distinct seed deleted."""
    (tmp_path / "a.poly").write_text(
        'fn main() {\n    let s = "a  b";\n}\n', encoding="utf-8"
    )
    (tmp_path / "b.poly").write_text(
        'fn main() {\n    let s = "a b";\n}\n', encoding="utf-8"
    )
    (tmp_path / "c.poly").write_text(
        'fn main() {\n    // same as b\n    let s = "a b";\n}\n', encoding="utf-8"
    )
    removed = fuzz_artifacts.prune_duplicates(tmp_path)
    assert removed == 1
    assert sorted(path.name for path in tmp_path.glob("*.poly")) == ["a.poly", "b.poly"]
