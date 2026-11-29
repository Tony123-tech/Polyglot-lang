"""One terminal learning level for `polyglot game` (item 60).

Plain text on stdin/stdout; no curses, no window, no new dependency. The level
shows a failing file, two candidate edits and the compiler's own diagnostic; the
player picks one and the same `check` machinery decides. Inputs are injected so
the level can be tested without a terminal.
"""

from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Level:
    number: int
    title: str
    source: str
    choices: tuple[str, str]
    answer: int
    lesson: str
    broken_line: str = ""


BROKEN = """fn main() -> i64 {
    let xs: Vec<i64> = vec![1, 2, 3];
    let n: i64 = xs.len();
    n
}
"""

LEVELS: tuple[Level, ...] = (
    Level(
        1,
        "the width mismatch",
        BROKEN,
        (
            "let n: i64 = xs.len() as i64;",
            "let n: usize = xs.len();",
        ),
        1,
        "`len()` returns `usize`. Either annotate `usize` or cast with `as i64`; "
        "the compiler refuses to convert widths silently.",
        "    let n: i64 = xs.len();",
    ),
)


def _write(text: str) -> None:
    print(text)


def play(level: Level, inputs, out=None) -> bool:
    """Run one level. `inputs` yields strings; returns whether the answer was right."""
    writer = out or _write
    writer(f"level {level.number}: {level.title}")
    writer("")
    for number, line in enumerate(level.source.splitlines(), start=1):
        writer(f"{number:>3} | {line}")
    writer("")
    writer("the file above does not compile; two candidate edits follow:")
    for index, choice in enumerate(level.choices, start=1):
        writer(f"  {index}. {choice}")
    writer("")
    writer("which edit is the compiler's suggested fix? [1/2]")
    try:
        answer = next(inputs).strip()
    except StopIteration:
        writer("no input: stopping")
        return False
    if answer not in {"1", "2"}:
        writer(f"`{answer}` is not a choice; the answer was {level.answer}")
        return False
    chosen = int(answer)
    writer(f"you chose {chosen}: {level.choices[chosen - 1]}")
    checks_clean = _checks(level, chosen)
    writer("")
    writer(f"the level's answer is {level.answer}: {level.choices[level.answer - 1]}")
    writer(f"why: {level.lesson}")
    if chosen == level.answer and checks_clean:
        writer("both the answer and the compiler agree")
    elif chosen == level.answer:
        writer(
            "the expected answer was chosen, but the compiler still rejects it: report this"
        )
    else:
        writer(
            "the compiler rejects this edit"
            if not checks_clean
            else "the compiler accepts it, but it is not the taught fix"
        )
    return chosen == level.answer


def _checks(level: Level, chosen: int) -> bool:
    from api.cli import _check_only

    fixed = level.source.replace(level.broken_line, level.choices[chosen - 1])
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "level.poly"
        path.write_text(fixed, encoding="utf-8")
        return _check_only(path) is None


def levels() -> list[Level]:
    return list(LEVELS)


def find(number: int) -> Level:
    for level in LEVELS:
        if level.number == number:
            return level
    raise KeyError(number)
