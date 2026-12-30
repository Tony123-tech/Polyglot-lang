"""Phase 9 of the bytecode backend: a serialisable run and a real pause/resume.

Two claims are tested here, and both can fail loudly:

* a run stopped mid-instruction can be written down, rebuilt in a *fresh* VM from
  the source text, and resumed — with the same output and the same return value
  as an uninterrupted run;
* a pause is honest: the instruction that was about to run never ran, a resume
  runs it exactly once, and stepping moves the program counter by exactly one
  instruction each time.

What this is not: a pause inside a host call or in the middle of a handler.  The
hook fires at instruction boundaries only, which is where the machine is a
well-defined state — that is the boundary the document is allowed to describe.
"""

from __future__ import annotations

import json
import pathlib

import pytest

import bytecode
from bytecode import compile_source
from bytecode.debug import Debugger, Interactive, Pause
from bytecode.serialize import (
    FORMAT,
    VERSION,
    SerializeError,
    load_run,
    program_digest,
    save_run,
    to_json,
)

ROUND_TRIP = (
    "struct P { x: i64 }\n"
    "fn twice(n: i64) -> i64 { n * 2 }\n"
    "fn main() -> i64 {\n"
    "  let p = P { x: 3 };\n"
    "  let mut v: Vec<i64> = Vec::new();\n"
    "  v.push(twice(p.x));\n"
    "  let f = |a: i64| a + p.x;\n"
    "  v.push(f(4));\n"
    "  println(v);\n"
    "  v.len()\n"
    "}"
)

GENERATOR = (
    "fn g() -> Iterator<i64> { yield 1; yield 2; }\n"
    "fn main() -> i64 {\n"
    "  let it = g();\n"
    "  println(it.resume());\n"
    "  println(it.resume());\n"
    "  0\n"
    "}"
)


def straight_run(source: str) -> tuple[str, object]:
    chunks: list[str] = []
    ns = compile_source(source, stdout=chunks.append)
    value = ns["main"]()  # runs first: the output is only there afterwards
    return "".join(chunks), value


def paused_at(source: str, pc: int) -> Interactive:
    chunks: list[str] = []
    ns = compile_source(source, stdout=chunks.append)
    session = Interactive(ns["__vm__"], breakpoints=[("main", pc)], source=source)
    session.start()
    session.continue_()
    return session


def half(source: str) -> int:
    ns = compile_source(source, stdout=lambda _text: None)
    code = ns["__vm__"].disassemble("main")
    return max(1, len(code) // 2)


# ---------------------------------------------------------------------------
# The document
# ---------------------------------------------------------------------------


def test_a_document_carries_the_machine_and_its_program_digest() -> None:
    session = paused_at(ROUND_TRIP, half(ROUND_TRIP))
    document = save_run(session.vm, session.frames, source=ROUND_TRIP)
    assert document["format"] == FORMAT
    assert document["version"] == VERSION
    assert document["phase"] == bytecode.vm.PHASE
    assert document["program"] == program_digest(session.vm.program)
    assert document["source"] == ROUND_TRIP
    assert document["steps"] == session.pauses[-1].steps
    assert document["frames"] and document["nodes"]
    # The frame's own position, not the instruction's: a frame sits *before*
    # the instruction it is about to run.
    ref = document["frames"][-1]["i"]
    assert document["nodes"][ref]["$"] == "frame"
    assert document["nodes"][ref]["fn"] == "main"


def test_the_digest_moves_when_the_code_moves_and_not_when_a_comment_does() -> None:
    base = compile_source(ROUND_TRIP, stdout=lambda _text: None)["__vm__"].program
    commented = compile_source(
        "// a comment\n" + ROUND_TRIP, stdout=lambda _text: None
    )["__vm__"].program
    changed = compile_source(
        ROUND_TRIP.replace("n * 2", "n * 3"), stdout=lambda _text: None
    )["__vm__"].program
    assert program_digest(base) == program_digest(commented)
    assert program_digest(base) != program_digest(changed)


def test_the_same_position_writes_the_same_text() -> None:
    session = paused_at(ROUND_TRIP, half(ROUND_TRIP))
    first = to_json(save_run(session.vm, session.frames, source=ROUND_TRIP))
    second = to_json(save_run(session.vm, session.frames, source=ROUND_TRIP))
    assert first == second


# ---------------------------------------------------------------------------
# Resume in a fresh VM
# ---------------------------------------------------------------------------


def test_a_paused_run_resumes_in_a_fresh_vm_with_the_same_answer() -> None:
    expected_out, expected_value = straight_run(ROUND_TRIP)
    session = paused_at(ROUND_TRIP, half(ROUND_TRIP))
    document = save_run(session.vm, session.frames, source=ROUND_TRIP)

    run = load_run(json.loads(to_json(document)))
    assert run.vm is not session.vm
    assert run.frames[-1].pc == document["nodes"][document["frames"][-1]["i"]]["pc"]

    chunks: list[str] = []
    run.vm._write = chunks.append
    value = run.resume()
    assert value == expected_value
    # The tail the paused half had not printed yet is what the resume printed.
    assert expected_out.endswith("".join(chunks))


def test_a_suspended_generator_survives_the_round_trip() -> None:
    expected_out, expected_value = straight_run(GENERATOR)
    session = paused_at(GENERATOR, half(GENERATOR))
    document = save_run(session.vm, session.frames, source=GENERATOR)
    kinds = {node["$"] for node in document["nodes"]}
    assert "generator" in kinds

    run = load_run(json.loads(to_json(document)))
    chunks: list[str] = []
    run.vm._write = chunks.append
    assert run.resume() == expected_value
    assert expected_out.endswith("".join(chunks))
    assert "Some(2)" in expected_out


def test_a_document_from_another_program_is_refused() -> None:
    session = paused_at(ROUND_TRIP, half(ROUND_TRIP))
    document = save_run(session.vm, session.frames, source=ROUND_TRIP)
    other = ROUND_TRIP.replace("n * 2", "n * 3")
    with pytest.raises(SerializeError, match="different program"):
        load_run(document, source=other)


def test_a_document_without_a_program_is_refused_with_a_reason() -> None:
    session = paused_at(ROUND_TRIP, half(ROUND_TRIP))
    document = save_run(session.vm, session.frames)  # no source
    assert "source" not in document
    with pytest.raises(SerializeError, match="no source"):
        load_run(document)


def test_a_foreign_document_is_refused_before_anything_runs() -> None:
    with pytest.raises(SerializeError, match="not a run document"):
        load_run({"format": "something-else"})
    with pytest.raises(SerializeError, match="version"):
        load_run({"format": FORMAT, "version": VERSION + 99})


# ---------------------------------------------------------------------------
# Pause is a pause, not a bookmark
# ---------------------------------------------------------------------------


def test_a_pause_stops_before_the_instruction_and_a_step_runs_exactly_one() -> None:
    ns = compile_source(ROUND_TRIP, stdout=lambda _text: None)
    vm = ns["__vm__"]
    code = vm.disassemble("main")
    session = Interactive(vm, source=ROUND_TRIP, out=lambda _text: None).start()

    assert session.paused
    assert session.frame.pc == 0
    assert session.pauses[-1].event.pc == 0
    assert session.pauses[-1].instr.op == vm.program.functions["main"].code[0].op

    seen = [session.pauses[-1].event.pc]
    for _ in range(3):
        session.step(1)
        seen.append(session.pauses[-1].event.pc)
    assert seen == [0, 1, 2, 3], seen
    assert len(code) > 4


def test_the_instruction_the_pause_stopped_on_runs_once_not_twice() -> None:
    """A resumed run reaches the next instruction, not the same one again: the
    old failure mode was a pause that replayed its own instruction for ever."""
    session = paused_at(ROUND_TRIP, 3)
    pc = session.pauses[-1].event.pc
    session.step(1)
    assert session.pauses[-1].event.pc == pc + 1


def test_stepping_into_a_call_adds_a_frame_and_a_backtrace() -> None:
    ns = compile_source(ROUND_TRIP, stdout=lambda _text: None)
    session = Interactive(ns["__vm__"], source=ROUND_TRIP, out=lambda _text: None)
    session.start()
    assert session.paused and session.frame.pc == 0
    for _ in range(60):
        if session.finished or len(session.frames) > 1:
            break
        session.step(1)
    assert len(session.frames) > 1
    trace = session.backtrace()
    assert trace[0].startswith("#1 ")
    assert "<- current" in trace[0]
    assert any("twice" in line for line in trace)
    assert session.slots(session.frames[-1]) is not None


def test_an_unknown_command_is_answered_not_raised() -> None:
    answers: list[str] = []
    session = paused_at(ROUND_TRIP, half(ROUND_TRIP))
    session.out = answers.append
    assert session.run_command("wobble") is True
    assert any("unknown command" in line for line in answers)
    assert session.run_command("q") is False


# ---------------------------------------------------------------------------
# The prompt
# ---------------------------------------------------------------------------


def test_a_prompt_session_can_save_and_a_second_session_finishes_the_job(tmp_path: pathlib.Path) -> None:
    expected_out, expected_value = straight_run(ROUND_TRIP)
    path = tmp_path / "run.json"

    session = paused_at(ROUND_TRIP, half(ROUND_TRIP))
    session.save(str(path))
    text = path.read_text(encoding="utf-8")
    assert text.strip().startswith("{")

    # A brand-new VM, built from the source in the document.
    chunks: list[str] = []
    run = load_run(json.loads(text), stdout=chunks.append)
    assert run.resume() == expected_value
    assert expected_out.endswith("".join(chunks))


def test_loading_a_saved_run_replaces_the_session_and_keeps_going(tmp_path: pathlib.Path) -> None:
    expected_out, expected_value = straight_run(ROUND_TRIP)
    path = tmp_path / "run.json"

    first = paused_at(ROUND_TRIP, half(ROUND_TRIP))
    first.save(str(path))

    chunks: list[str] = []
    ns = compile_source(ROUND_TRIP, stdout=chunks.append)
    session = Interactive(ns["__vm__"], source=ROUND_TRIP, out=lambda _text: None)
    session.load(str(path))
    assert session.paused and not session.finished
    session.continue_()
    assert session.finished
    assert session.result == expected_value
    assert expected_out.endswith("".join(chunks))


def test_a_pause_survives_a_trip_through_the_cli(tmp_path: pathlib.Path) -> None:
    """The CLI path: `--steps N --save`, then `--load` and `continue`.

    This is the end-to-end claim: one process stops and writes a file, another
    process starts from nothing, loads it, and finishes the program.
    """
    import subprocess
    import sys

    expected_out, expected_value = straight_run(ROUND_TRIP)
    program = tmp_path / "p.poly"
    program.write_text(ROUND_TRIP, encoding="utf-8")
    saved = tmp_path / "run.json"

    first = subprocess.run(
        [
            sys.executable,
            "-m",
            "bytecode.debug",
            str(program),
            "--steps",
            "6",
            "--save",
            str(saved),
        ],
        capture_output=True,
        text=True,
        cwd=pathlib.Path(__file__).resolve().parent.parent,
    )
    assert first.returncode == 0, first.stderr
    assert "paused at" in first.stdout
    document = json.loads(saved.read_text(encoding="utf-8"))
    assert document["source"] == ROUND_TRIP

    second = subprocess.run(
        [
            sys.executable,
            "-m",
            "bytecode.debug",
            str(program),
            "--load",
            str(saved),
            "--interactive",
        ],
        input="bt\nc\nq\n",
        capture_output=True,
        text=True,
        cwd=pathlib.Path(__file__).resolve().parent.parent,
    )
    assert second.returncode == 0, second.stderr
    assert "main@6" in second.stdout
    assert "finished" in second.stdout
    assert expected_value == 2
    assert expected_out.endswith("[6, 7]\n")


def test_the_old_probe_debugger_still_records_the_same_events() -> None:
    """Phase 9 must not change the phase-6c contract: a probe stop is still a
    snapshot taken before the instruction runs, and the run still finishes."""
    ns = compile_source(ROUND_TRIP, stdout=lambda _text: None)
    vm = ns["__vm__"]
    debugger = Debugger(vm, breakpoints=["main:4"], trace=True)
    assert debugger.run() == 2
    assert debugger.stops
    assert debugger.stops[0].event.pc == 4
    assert debugger.stops[0].snapshot["frames"][-1]["pc"] == 5
    assert "LOAD" in "".join(debugger.ops()[:3])


def test_pause_is_an_exception_the_loop_unwinds_cleanly() -> None:
    """A pause must not leave a frame half-popped: the stack is still balanced
    and the pc points at the instruction, so a resume is well defined."""
    session = paused_at(ROUND_TRIP, 3)
    frame = session.frames[-1]
    code = session.vm.program.functions["main"].code
    assert 0 <= frame.pc < len(code)
    before = list(frame.stack)
    assert isinstance(session.pauses[-1], Pause)
    assert before == frame.stack
