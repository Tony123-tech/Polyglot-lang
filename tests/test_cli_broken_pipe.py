"""`polyglot ... | head` closes the pipe mid-write (SPEC 10.128).

The generic handler used to print a `BrokenPipeError` traceback, saying the
command failed when the earlier lines had already done their job.
"""

from __future__ import annotations

from api.cli import main


class _ClosedPipe:
    """A stdout stand-in that fails like a closed pipe on the first write."""

    encoding = "utf-8"

    def write(self, text: str) -> int:
        raise BrokenPipeError(32, "Broken pipe")

    def flush(self) -> None:
        raise BrokenPipeError(32, "Broken pipe")


def test_broken_pipe_exits_141_without_a_traceback(monkeypatch, capsys):
    monkeypatch.setattr("sys.stdout", _ClosedPipe())
    assert main(["explain", "E001"]) == 141
    captured = capsys.readouterr()
    assert "BrokenPipeError" not in captured.err
    assert "Traceback" not in captured.err


def test_broken_pipe_does_not_swallow_a_real_error(capsys):
    assert main(["explain", "E999"]) == 1
    captured = capsys.readouterr()
    assert "E999" in captured.err
