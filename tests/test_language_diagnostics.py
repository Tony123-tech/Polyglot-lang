"""Carrier and `?` diagnostics name the type they wanted."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(tmp_path: Path, source: str, backend: str = "python"):
    path = tmp_path / "main.poly"
    path.write_text(source, encoding="utf-8")
    env = os.environ.copy()
    env["PYTHONPATH"] = str(ROOT)
    env.pop("POLYGLOT_CLI_SUBPROCESS", None)
    return subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(path), "--backend", backend],
        check=False,
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
    )


def test_question_mark_rejects_a_plain_value(tmp_path: Path) -> None:
    completed = _run(
        tmp_path,
        """fn main() {
    let x = 3;
    let y = x?;
    print(y);
}
""",
    )
    assert completed.returncode != 0
    assert "`?` needs `Option<T>` or `Result<T, E>`" in completed.stderr
    assert "found `i64`" in completed.stderr


def test_if_let_names_the_carrier_it_needs(tmp_path: Path) -> None:
    completed = _run(
        tmp_path,
        """fn main() {
    let x = 3;
    if let Some(v) = x {
        print(v);
    }
}
""",
    )
    assert completed.returncode != 0
    assert "`Some` belongs to `Option`" in completed.stderr
    assert "`i64`" in completed.stderr


def test_while_let_names_the_carrier_it_needs(tmp_path: Path) -> None:
    completed = _run(
        tmp_path,
        """fn main() {
    let x = 3;
    while let Ok(v) = x {
        print(v);
        break;
    }
}
""",
    )
    assert completed.returncode != 0
    assert "`Ok` belongs to `Result`" in completed.stderr
    assert "`i64`" in completed.stderr


def test_if_let_still_accepts_the_right_carrier(tmp_path: Path) -> None:
    completed = _run(
        tmp_path,
        """fn main() {
    let x: Option<i64> = Some(3);
    if let Some(v) = x {
        print(v);
    }
}
""",
    )
    assert completed.returncode == 0, completed.stderr
    assert completed.stdout == "3\n"


def test_index_error_names_index_and_length(tmp_path: Path) -> None:
    source = """fn main() {
    let v = vec![1, 2, 3];
    print(v[7]);
}
"""
    for backend in ("python", "native"):
        completed = _run(tmp_path, source, backend)
        assert completed.returncode != 0, backend
        message = completed.stderr
        assert "index 7" in message or "the index is 7" in message, (
            backend,
            message,
        )
        assert "length 3" in message or "len is 3" in message, (backend, message)
