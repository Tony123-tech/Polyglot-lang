"""A rename that has to prove it stayed one binding.

An editor's rename is easy to write and easy to get wrong: replace every token
with the old spelling and a second `x` in another function silently changes with
it. The scope walk already knows which `Ident`s belong to which binder
(SPEC 10.306), so the edit itself is mechanical — what is not mechanical is
knowing the edit was right.

So this module does three things in order: build the edit list from one binding,
splice the text, and then *re-run the walk on the new text* to check that the
resulting program has the same bindings it had before, with exactly one name
changed. If the check fails, no text is written. That is the whole difference
between "renamed" and "renamed and still the program I meant".
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any

from compiler.analysis.scope import Binding, bindings
from compiler.analysis.spans import binding_at_offset, name_span, offset_of
from compiler.core.lexer import Lexer
from compiler.core.parser import Parser


@dataclass(frozen=True)
class Edit:
    """One replacement: `text[start:end]` becomes `replacement`."""

    start: int
    end: int
    replacement: str

    def apply(self, text: str) -> str:
        return text[: self.start] + self.replacement + text[self.end :]


@dataclass
class Outcome:
    """What the rename would do, and whether it survived the check."""

    binding: Binding | None = None
    edits: list[Edit] = field(default_factory=list)
    text: str | None = None
    problems: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems and self.text is not None

    def diff_lines(self, original: str) -> list[str]:
        """One line per edit: `line: old -> new`."""
        out = []
        for edit in self.edits:
            line = original.count("\n", 0, edit.start) + 1
            before = original[edit.start : edit.end]
            out.append(f"{line}: {before} -> {edit.replacement}")
        return out


def _signature(program: Any) -> Counter[tuple[str, str, int]]:
    """Every binding as `(name, kind, use count)`; order does not matter."""
    return Counter((item.name, item.kind, len(item.uses)) for item in bindings(program))


def _parse(text: str) -> Any:
    return Parser(Lexer(text).lex()).parse_program()


def _spans(binding: Binding, text: str) -> list[tuple[int, int]]:
    """The declaration's name extent and every use's, in source order."""
    found: list[tuple[int, int]] = []
    for node in [binding.node, *binding.uses]:
        if node is None:
            continue
        span = name_span(node, binding.name, text)
        if span is not None and span not in found:
            found.append(span)
    found.sort()
    return found


def plan(text: str, line: int, col: int, new_name: str) -> Outcome:
    """Build the edits for renaming the binding at 1-based `(line, col)`."""
    if not new_name.isidentifier():
        return Outcome(problems=[f"`{new_name}` is not an identifier"])
    try:
        program = _parse(text)
    except Exception as error:  # a file that cannot parse cannot be edited
        return Outcome(problems=[f"cannot parse: {error}"])

    binding = binding_at_offset(program, text, offset_of(text, line, col))
    if binding is None:
        return Outcome(problems=[f"nothing at {line}:{col} is a name this walk binds"])
    if binding.kind == "item":
        return Outcome(
            binding=binding,
            problems=[
                "an `item`'s uses include `Path` segments the scope walk does "
                "not read, so a rename here would miss them"
            ],
        )
    if binding.name == new_name:
        return Outcome(binding=binding, problems=["the name is already that"])
    if binding.scope.lookup(new_name) is not None:
        return Outcome(
            binding=binding,
            problems=[
                f"`{new_name}` is already bound where `{binding.name}` lives; "
                "renaming would shadow it instead of replacing it"
            ],
        )

    found = _spans(binding, text)
    if not found:
        return Outcome(
            binding=binding, problems=["the name does not appear in the text"]
        )
    edits = [Edit(start, end, new_name) for start, end in found]

    spliced = text
    for edit in sorted(edits, key=lambda item: item.start, reverse=True):
        spliced = edit.apply(spliced)

    problems: list[str] = []
    try:
        after = _parse(spliced)
    except Exception as error:
        return Outcome(
            binding=binding,
            edits=edits,
            problems=[f"the result does not parse: {error}"],
        )

    before_signature = _signature(program)
    after_signature = _signature(after)
    expected = Counter(before_signature)
    expected[(binding.name, binding.kind, len(binding.uses))] -= 1
    if expected[(binding.name, binding.kind, len(binding.uses))] == 0:
        del expected[(binding.name, binding.kind, len(binding.uses))]
    expected[(new_name, binding.kind, len(binding.uses))] += 1

    if after_signature != expected:
        missing = expected - after_signature
        extra = after_signature - expected
        if missing:
            problems.append(f"the walk lost: {_render(missing)}")
        if extra:
            problems.append(f"the walk gained: {_render(extra)}")

    if problems:
        return Outcome(binding=binding, edits=edits, problems=problems)
    return Outcome(binding=binding, edits=edits, text=spliced)


def _render(counter: Counter[tuple[str, str, int]]) -> str:
    parts = []
    for (name, kind, uses), count in sorted(counter.items()):
        times = f" x{count}" if count > 1 else ""
        parts.append(f"{name} ({kind}, {uses} uses){times}")
    return ", ".join(parts)


def rename_at_offset(text: str, offset: int, new_name: str) -> Outcome:
    """Build the edits for renaming the binding covering a character `offset`."""
    line = text.count("\n", 0, max(0, offset)) + 1
    column = offset - (text.rfind("\n", 0, max(0, offset)) + 1) + 1
    return plan(text, line, column, new_name)
