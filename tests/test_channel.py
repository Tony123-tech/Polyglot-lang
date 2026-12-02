"""`mpsc::channel` carries values from a sender to a receiver.

The language runs one thread, so `recv` takes whatever is queued and yields
`None` instead of blocking; `send` reports whether the value was queued.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.test_f1_cli import _run_cli

CHANNEL = """\
fn main() -> i64 {
    let (tx, rx) = mpsc::channel();
    println!("{}", tx.send(1));
    println!("{}", tx.send(2));
    println!("{:?}", rx.try_recv());
    println!("{:?}", rx.recv());
    println!("{:?}", rx.recv());
    return 0;
}
"""


def _write(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "c.poly"
    path.write_text(source, encoding="utf-8")
    return path


def _run(tmp_path: Path, source: str, backend: str):
    previous = os.environ.get("POLYGLOT_CLI_SUBPROCESS")
    if backend == "native":
        os.environ["POLYGLOT_CLI_SUBPROCESS"] = "1"
    try:
        return _run_cli("run", str(_write(tmp_path, source)), "--backend", backend)
    finally:
        if backend == "native":
            if previous is None:
                del os.environ["POLYGLOT_CLI_SUBPROCESS"]
            else:
                os.environ["POLYGLOT_CLI_SUBPROCESS"] = previous


@pytest.mark.parametrize("backend", ["python", "native"])
def test_channel_delivers_in_order(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, CHANNEL, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:5] == [
        "true",
        "true",
        "Some(1)",
        "Some(2)",
        "None",
    ]
