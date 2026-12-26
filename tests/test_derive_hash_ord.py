"""`#[derive(Hash, Ord)]` and a written impl that wins (SPEC 8.23.19, 10.261).

Four behaviours are pinned here: a hashed struct works as a `HashMap` key,
`Ord` compares fields in declaration order, a hand-written `impl Clone` takes
over from the derive, and a hand-written `impl Debug` supplies the `{:?}`
text. The two backends have to agree on every one of them.
"""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from tests.test_f1_cli import _run_cli

PROGRAM = """\
#[derive(Hash, PartialEq, Eq)]
struct Key {
    id: i64,
    name: String,
}

#[derive(Ord, PartialEq, Eq)]
struct Rank {
    score: i64,
    name: String,
}

#[derive(Clone)]
struct Tag {
    x: i64,
}

impl Clone for Tag {
    fn clone(&self) -> Tag { Tag { x: self.x + 100 } }
}

#[derive(Debug)]
struct Note {
    text: String,
}

impl Debug for Note {
    fn to_debug(&self) -> String { "note" }
}

fn main() -> i64 {
    let mut seen: HashMap<Key, i64> = HashMap::new();
    seen.insert(Key { id: 1, name: "a" }, 7);
    seen.insert(Key { id: 2, name: "b" }, 9);
    println!("{}", seen.get(Key { id: 1, name: "a" }).unwrap());

    let low = Rank { score: 3, name: "c" };
    let high = Rank { score: 5, name: "a" };
    println!("{}", low < high);
    println!("{}", high < low);

    let t = Tag { x: 1 };
    println!("{}", t.clone().x);

    println!("{:?}", Note { text: "ignored" });
    return 0;
}
"""

F64_KEY = """\
#[derive(Hash)]
struct Bad {
    x: f64,
}

fn main() -> i64 { 0 }
"""


def _write(tmp_path: Path, source: str) -> Path:
    path = tmp_path / "d.poly"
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
def test_the_four_derives_agree(tmp_path: Path, backend: str) -> None:
    result = _run(tmp_path, PROGRAM, backend)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[:5] == ["7", "true", "false", "101", "note"]


@pytest.mark.parametrize("backend", ["python", "native"])
def test_a_float_field_cannot_be_hashed_or_ordered(
    tmp_path: Path, backend: str
) -> None:
    result = _run(tmp_path, F64_KEY, backend)
    assert result.returncode != 0
    assert "requires every field to be Hash-able" in result.stderr
    assert "`x` is f64" in result.stderr
