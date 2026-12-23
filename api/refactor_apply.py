"""`polyglot refactor --apply`: rewrite a repeated block into a function.

Detection lives in :mod:`api.refactor_suggest`; this module is the part that
touches the file.  It is deliberately narrower than the suggestion list:

* only ``extract-function`` candidates are applied, because a ``while`` to
  ``for`` rewrite needs the loop's entry value and a proof that the counter is
  not read afterwards;
* the repeated block must declare every name it uses (the same check the
  language server applies to its extract action), so no free-variable renaming
  is invented;
* every statement in the block must be one line, so a line splice names the
  text the parser named;
* the edited file must parse and check before anything is written.  A candidate
  that fails that last test is refused, not written and reported.

The rewrite replaces every occurrence with a call and appends one function
after the last line.  The result is checked with the language server's own
document validator, so the CLI and the editor cannot disagree about whether the
edit compiles.
"""

from __future__ import annotations

import re
from pathlib import Path

from api.refactor_suggest import MIN_SEQUENCE, Suggestion, suggest
from compiler.core.include_expander import load_program
from compiler.core.lexer import lex
from compiler.core.parser import parse


class ApplyRefused(Exception):
    """The candidate cannot be applied without inventing a rewrite."""


def _check_document(text: str) -> list[str]:
    """Return the diagnostics the language server would publish for ``text``."""

    from api.lsp import _validate_document

    return [
        str(item.get("message", "invalid edit"))
        for item in _validate_document(text, "refactor.poly")
    ]


def _block_text(lines: list[str], start_line: int, count: int) -> str:
    start = start_line - 1
    end = start + count
    if start < 0 or end > len(lines):
        raise ApplyRefused(f"line {start_line} is outside the file")
    block = "\n".join(lines[start:end])
    try:
        wrapped = parse(lex(f"fn __extracted_check() {{\n{block}\n}}\n"))
    except Exception as error:
        raise ApplyRefused(f"the block at line {start_line} does not parse: {error}")
    body = wrapped.items[0].body
    if body is None or len(body.stmts) != count:
        raise ApplyRefused(
            f"the block at line {start_line} spans lines, so one statement per "
            "line is required for a line splice"
        )
    return block


def _free_name_check(text: str, block: str) -> None:
    from api.lsp import _block_declares_everything_it_uses

    if not _block_declares_everything_it_uses(text, block):
        raise ApplyRefused(
            "the block uses a name it does not declare, so extracting it would "
            "need free-variable renaming"
        )


def _new_name(text: str) -> str:
    existing = set(re.findall(r"(?m)^\s*fn\s+([A-Za-z_]\w*)", text))
    name = "extracted"
    counter = 1
    while name in existing:
        name = f"extracted_{counter}"
        counter += 1
    return name


def apply_extraction(text: str, suggestion: Suggestion) -> tuple[str, str]:
    """Return (new source, function name) for one extract suggestion."""

    occurrences = suggestion.occurrences
    if len(occurrences) < 2:
        raise ApplyRefused("an extraction needs at least two occurrences")
    occurrences = tuple(sorted(set(occurrences)))
    counts = {count for _line, count in occurrences}
    if len(counts) != 1 or counts.pop() < MIN_SEQUENCE:
        raise ApplyRefused(
            "the occurrences cover different numbers of statements"
        )

    lines = text.split("\n")
    # Every occurrence must name the same text; a shape match that is not the
    # same text would need a parameter, which is the free-variable case again.
    blocks = [_block_text(lines, line, count) for line, count in occurrences]
    if len(set(blocks)) != 1:
        raise ApplyRefused(
            "the occurrences have the same shape but not the same text"
        )
    block = blocks[0]
    if any(word in block for word in ("return", "break", "continue")):
        raise ApplyRefused("the block leaves its own block; a call cannot")
    if not block.rstrip().endswith((";", "}")):
        raise ApplyRefused("the block does not end in a statement")
    _free_name_check(text, block)

    name = _new_name(text)
    # Replace from the last occurrence so earlier line numbers stay valid.
    new_lines = list(lines)
    for line, count in reversed(occurrences):
        indent = new_lines[line - 1][
            : len(new_lines[line - 1]) - len(new_lines[line - 1].lstrip())
        ]
        new_lines[line - 1 : line - 1 + count] = [f"{indent}{name}();"]
    lead = "\n" if text.endswith("\n") else "\n\n"
    appended = f"{lead}fn {name}() {{\n{block}\n}}\n"
    candidate = "\n".join(new_lines).rstrip("\n") + appended

    diagnostics = _check_document(candidate)
    if diagnostics:
        raise ApplyRefused(
            "the rewritten file does not check: " + "; ".join(diagnostics[:3])
        )
    return candidate, name


def apply_file(path: Path) -> list[str]:
    """Apply every safe extraction candidate; return one report line each."""

    text = path.read_text(encoding="utf-8")
    report: list[str] = []
    program = load_program(str(path))
    changed = True
    while changed:
        changed = False
        for suggestion in suggest(program):
            if suggestion.kind != "extract-function":
                continue
            try:
                text, name = apply_extraction(text, suggestion)
            except ApplyRefused as error:
                report.append(f"skipped line {suggestion.line}: {error}")
                continue
            path.write_text(text, encoding="utf-8")
            report.append(
                f"line {suggestion.line}: extracted `{name}()` from "
                f"{len(suggestion.occurrences)} occurrence(s)"
            )
            program = load_program(str(path))
            changed = True
            break
    if not report:
        report.append("nothing to apply: no safe extraction candidate")
    return report
