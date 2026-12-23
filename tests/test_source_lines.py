"""Debugger stops name the `.poly` line, not the generated module's line 1.

The Python backend stamps each generated declaration with the line it was
written on, and exposes the same mapping as `last_source_map`. A stop in
`helper` says line 1 and a stop in `main` says line 5, because those are the
lines the writer typed.
"""

from __future__ import annotations

from pathlib import Path

from api.cli import main
from api.source_map import SourceMap
from backends import get_backend
from compiler.core.include_expander import load_program

PROGRAM = """\
fn helper(n: i64) -> i64 {
    n + 1
}

fn main() -> i64 {
    let x: i64 = helper(1);
    x
}
"""


def _write(tmp_path: Path) -> Path:
    path = tmp_path / "lines.poly"
    path.write_text(PROGRAM, encoding="utf-8")
    return path


def _debug(path: Path, tmp_path: Path, function: str, commands: str, capsys):
    script = tmp_path / "commands.txt"
    script.write_text(commands, encoding="utf-8")
    assert (
        main(
            [
                "debug",
                str(path),
                "--break",
                function,
                "--commands",
                str(script),
            ]
        )
        == 0
    )
    return capsys.readouterr().out


def test_a_stop_in_main_names_its_line(tmp_path, capsys):
    out = _debug(_write(tmp_path), tmp_path, "main", "continue\n", capsys)

    assert "stopped in `main` at line 5" in out
    assert "no source lines" not in out


def test_a_stop_in_helper_names_its_line_and_its_local(tmp_path, capsys):
    out = _debug(_write(tmp_path), tmp_path, "helper", "print n\ncontinue\n", capsys)

    assert "stopped in `helper` at line 1" in out
    assert "n = 1" in out


def test_the_backend_exposes_the_map_it_used(tmp_path):
    backend = get_backend("python", trusted=True)
    backend.compile(load_program(str(_write(tmp_path))))

    source_map = backend.last_source_map

    assert isinstance(source_map, SourceMap)
    assert source_map.line(5) == 5
    assert source_map.line(1) == 1
    assert source_map.map_line(5) == (5, None)


def test_a_runtime_failure_names_the_source_line(tmp_path, capsys):
    path = tmp_path / "bad.poly"
    path.write_text(
        "fn main() -> i64 {\n"
        "    let v: Vec<i64> = vec![1];\n"
        "    let i: usize = 7;\n"
        "    v[i]\n"
        "}\n",
        encoding="utf-8",
    )

    assert main(["run", str(path)]) == 1
    err = capsys.readouterr().err

    assert "E002" in err
    assert "line 4" in err
