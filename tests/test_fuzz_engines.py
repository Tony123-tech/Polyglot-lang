"""The glue between the third-party fuzzers and the campaign.

Nothing here needs Atheris, Hypothesis, Grammarinator or Schemathesis
installed: the parts that would are either a subprocess or an import guarded by
``availability``.  What is tested is the logic that decides *what* a backend
does — the byte-to-decision decoder, the allowlist filter, the argument
splitter, the artifact writer — because those are the pieces that quietly turn a
finding into silence or a known drift into a false alarm.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from tools import fuzz_corpus, fuzz_engines, fuzz_targets

pytestmark = pytest.mark.core_only


def test_an_unknown_backend_is_refused_by_name() -> None:
    assert "unknown backend" in (fuzz_engines.availability("nonesuch") or "")


def test_every_known_backend_answers() -> None:
    for backend in fuzz_engines.BACKENDS:
        reason = fuzz_engines.availability(backend)
        assert reason is None or isinstance(reason, str)


# ---------------------------------------------------------------------------
# The byte decoder
# ---------------------------------------------------------------------------


def test_decoding_is_deterministic() -> None:
    """The same bytes must give the same case, or a repro is not a repro."""
    payload = bytes(range(32))
    first = fuzz_engines.decode_decisions(payload)
    second = fuzz_engines.decode_decisions(payload)
    assert first.source == second.source
    assert first.mutations == second.mutations
    assert first.name == second.name


def test_decoding_gives_a_program_that_parses() -> None:
    """Every byte string has to yield a parseable program.

    This is the whole point of decoding bytes into generator *decisions*: a
    random program text is almost always a parse error, and a parse error
    reaches no lane, so libFuzzer would spend its corpus on the lexer.
    """
    for payload in (b"", b"\x00", b"\xff" * 40, bytes(range(200))):
        case = fuzz_engines.decode_decisions(payload)
        assert fuzz_targets.parse_error(case.source) == ""


def test_decoding_only_applies_mutations_the_source_supports() -> None:
    case = fuzz_engines.decode_decisions(bytes([0, 0, 0, 0, 0, 1, 2, 3, 4, 5, 6, 7]))
    assert len(case.mutations) <= 3
    assert fuzz_targets.parse_error(case.source) == ""


# ---------------------------------------------------------------------------
# The allowlist
# ---------------------------------------------------------------------------


class _Verdict:
    def __init__(
        self, kind: str, feature: str, fingerprint: str = "", detail: str = ""
    ):
        self.kind = kind
        self.feature = feature
        self.fingerprint = fingerprint
        self.detail = detail
        self.walls: tuple[object, ...] = ()


def _allow() -> dict:
    return {
        "expected": {
            "reference_raises": {"features": ["exception"], "reason": "known"},
            "false_diag": [
                {"features": ["exception"], "reason": "defer"},
                {"codes": ["E014"], "reason": "optional chain on a non-Option"},
            ],
            "c99_mismatch": {"fingerprints": ["8d570a492468"], "reason": "open"},
        }
    }


def test_a_kind_rule_matches_by_feature() -> None:
    allow = _allow()
    assert fuzz_engines.allowed(_Verdict("reference_raises", "exception"), allow)
    assert not fuzz_engines.allowed(_Verdict("reference_raises", "arithmetic"), allow)


def test_a_list_of_rules_is_matched_by_any_entry() -> None:
    """`false_diag` carries two reasons and has to stay two reasons."""
    allow = _allow()
    assert fuzz_engines.allowed(_Verdict("false_diag", "exception"), allow)
    assert fuzz_engines.allowed(
        _Verdict("false_diag", "option", detail="error[E014]: bad subject"), allow
    )
    assert not fuzz_engines.allowed(
        _Verdict("false_diag", "option", detail="error[E003]: something else"), allow
    )


def test_a_rule_without_constraints_matches_the_kind() -> None:
    allow = {"expected": {"whatever": {"reason": "all of it"}}}
    assert fuzz_engines.allowed(_Verdict("whatever", "anything"), allow)


def test_a_fingerprint_rule_needs_the_fingerprint() -> None:
    allow = _allow()
    assert fuzz_engines.allowed(
        _Verdict("c99_mismatch", "control_flow", "8d570a492468"), allow
    )
    assert not fuzz_engines.allowed(
        _Verdict("c99_mismatch", "control_flow", "000000000000"), allow
    )


def test_an_unknown_kind_is_never_allowed() -> None:
    assert not fuzz_engines.allowed(_Verdict("surprise", "anything"), _allow())


def test_the_real_allowlist_parses() -> None:
    """The shipped file must load, and the defer drift must be filtered.

    The first Atheris run reported `false_diag`/`exception` as new.  It is not
    new: `tools/fuzz_allow.json` has carried it since the `defer` decision, and
    a backend that skipped the file would report it on every run.
    """
    allow = fuzz_engines.load_allow()
    assert allow, "tools/fuzz_allow.json did not load"
    assert fuzz_engines.allowed(_Verdict("false_diag", "exception"), allow)


# ---------------------------------------------------------------------------
# Arguments
# ---------------------------------------------------------------------------


def test_the_argument_splitter_keeps_foreign_flags() -> None:
    artifacts, seconds, rest = fuzz_engines.split_arguments(
        ["-max_total_time=20", "--artifacts", "/tmp/x", "--seconds", "30", "corpus"]
    )
    assert artifacts == Path("/tmp/x")
    assert seconds == 30.0
    assert rest == ["-max_total_time=20", "corpus"]


def test_the_splitter_accepts_the_equals_form() -> None:
    artifacts, seconds, rest = fuzz_engines.split_arguments(
        ["--artifacts=/tmp/y", "--seconds=5", "-runs=1"]
    )
    assert artifacts == Path("/tmp/y")
    assert seconds == 5.0
    assert rest == ["-runs=1"]


def test_the_splitter_leaves_an_empty_list_empty() -> None:
    artifacts, seconds, rest = fuzz_engines.split_arguments([])
    assert artifacts == fuzz_engines.BUILD
    assert seconds == 60.0
    assert rest == []


# ---------------------------------------------------------------------------
# The artifact writer
# ---------------------------------------------------------------------------


def test_a_recorded_case_is_replayable(tmp_path: Path) -> None:
    """`record` must produce what `fast_fuzz --replay` reads.

    One writer for five backends exists so that a case found by Atheris replays
    through the same path as one found by the in-house generator; a second
    format would mean a second replay path and a case nobody can rerun.
    """
    source = 'fn main() -> i64 {\n    println!("replay me");\n    0\n}\n'
    verdict = _Verdict("false_diag", "exception", fingerprint="abc123abc123")
    verdict.status = "candidate"  # type: ignore[attr-defined]
    verdict.layer = 2  # type: ignore[attr-defined]
    verdict.lane = None  # type: ignore[attr-defined]
    verdict.reference = None  # type: ignore[attr-defined]

    path = fuzz_engines.record(
        "atheris", source, verdict, artifacts=tmp_path, name="s", feature="exception"
    )

    assert (path / "source.poly").read_text() == source
    manifest = json.loads((path / "manifest.json").read_text())
    assert manifest["fingerprint"] == "abc123abc123"
    assert manifest["kind"] == "false_diag"
    assert manifest["status"] == "candidate"
    assert (path / "reproduce.sh").exists()


def test_a_backend_without_its_tool_says_so_and_succeeds(capsys) -> None:
    """A missing tool is a skip, not a failure.

    `make fuzz-backends` runs all five on a machine that will never have all
    five; the exit code has to mean "the run happened", not "everything was
    installed".
    """
    code = fuzz_engines.run("schemathesis", quiet=False)
    captured = capsys.readouterr()
    if fuzz_engines.availability("schemathesis") is None:
        assert "no --schema given" in captured.err
    else:
        assert "skipped:" in captured.err
    assert code == 0


# ---------------------------------------------------------------------------
# An unbounded budget (`--keep-going`)
# ---------------------------------------------------------------------------


def test_an_unbounded_atheris_run_drops_the_time_flag(monkeypatch) -> None:
    """`--keep-going` maps `--cases` onto libFuzzer's `-runs`, not 300 s.

    `_main` used to hand every non-inhouse backend `DEFAULT_SECONDS`, so a
    `--keep-going` run of Grammarinator or Atheris still stopped at the five
    minute mark.
    """
    monkeypatch.setattr(fuzz_engines, "availability", lambda backend: None)
    seen: list[list[str]] = []
    monkeypatch.setattr(
        fuzz_engines, "atheris_main", lambda argv: seen.append(list(argv)) or 0
    )
    fuzz_engines.run("atheris", seconds=None, max_examples=25, artifacts=Path("/tmp/x"))
    assert seen == [["-runs=25", "-rss_limit_mb=2048", "--artifacts", "/tmp/x"]]


def test_a_bounded_atheris_run_keeps_the_time_flag(monkeypatch) -> None:
    monkeypatch.setattr(fuzz_engines, "availability", lambda backend: None)
    seen: list[list[str]] = []
    monkeypatch.setattr(
        fuzz_engines, "atheris_main", lambda argv: seen.append(list(argv)) or 0
    )
    fuzz_engines.run("atheris", seconds=30.0, artifacts=Path("/tmp/x"))
    assert seen == [
        ["-max_total_time=30", "-rss_limit_mb=2048", "--artifacts", "/tmp/x"]
    ]


def test_an_unbounded_hypofuzz_run_says_it_has_no_case_target(
    monkeypatch, capsys
) -> None:
    """HypoFuzz can only be stopped by a clock, so it must not lie silently."""
    monkeypatch.setattr(fuzz_engines, "availability", lambda backend: None)
    budgets: list[float] = []
    monkeypatch.setattr(
        fuzz_engines,
        "hypofuzz_main",
        lambda seconds, seed, artifacts, quiet: budgets.append(seconds) or 0,
    )
    fuzz_engines.run("hypofuzz", seconds=None, artifacts=Path("/tmp/x"))
    assert budgets == [fuzz_engines.UNBOUNDED_FALLBACK_SECONDS]
    assert "no case target" in capsys.readouterr().err


# ---------------------------------------------------------------------------
# Grammarinator feeds the corpus it claims to feed
# ---------------------------------------------------------------------------


class _Done:
    returncode = 0
    stdout = ""
    stderr = ""


def test_grammarinator_harvests_into_the_directory_the_campaign_reads(
    tmp_path, monkeypatch
) -> None:
    """A seed written anywhere else is a seed the next run never mutates.

    `grammarinator_main` used to keep what it parsed in `build/fuzz/harvested`
    while `fuzz_corpus.corpus_dir` points at `build/fuzz/corpus`, so the closed
    loop needed a human running `--corpus-dir` between batches.
    """
    repo = tmp_path / "repo"
    build = repo / "build" / "fuzz"
    grammar_build = build / "grammarinator"
    processed = grammar_build / "gen"
    raw = grammar_build / "raw"

    monkeypatch.setattr(fuzz_engines, "REPO", repo)
    monkeypatch.setattr(fuzz_engines, "BUILD", build)
    monkeypatch.setattr(fuzz_engines, "GRAMMAR_BUILD", grammar_build)
    monkeypatch.setattr(fuzz_engines, "which", lambda tool: "/bin/true")
    monkeypatch.setattr(
        fuzz_engines,
        "evaluate",
        lambda *a, **k: type("V", (), {"status": "agree", "extra": {}})(),
    )

    def fake_run(command, *, timeout, extra_env=None):
        argv = [str(part) for part in command]
        # `which` is stubbed, so the tool name is gone; the flags identify the
        # call instead.
        if "--sys-path" not in argv:
            processed.mkdir(parents=True, exist_ok=True)
            (processed / "ProgramGenerator.py").write_text("x = 1\n")
            return _Done()
        else:
            raw.mkdir(parents=True, exist_ok=True)
            (raw / "case_0.poly").write_text("let x: i64 = 1;\n")
            return _Done()
        raise AssertionError(f"unexpected command: {argv}")

    monkeypatch.setattr(fuzz_engines, "_run", fake_run)

    code = fuzz_engines.grammarinator_main(
        seconds=30.0, count=1, artifacts=tmp_path / "art", quiet=True
    )

    assert code == 0
    corpus = fuzz_corpus.corpus_dir(repo)
    kept = sorted(corpus.glob("grammarinator_*.poly"))
    assert len(kept) == 1, f"nothing harvested into {corpus}"
    assert "let x: i64 = 1;" in kept[0].read_text()
    assert not (build / "harvested").exists()
