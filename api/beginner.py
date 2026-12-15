"""`polyglot check --beginner`: the same diagnostic, said plainly.

Nothing is hidden or replaced. The technical block still prints first — the
found/expected types, the span, the help line — and this module adds a short
paragraph after it. A beginner mode that removes the machine-readable part
teaches the reader to depend on the simplification instead of the message.

The plain texts name the *kind* of mistake, not the fix: `as` may be wrong, a
guard may be the wrong guard, and a missing include may be a typo in the path.
"""

from __future__ import annotations

PLAIN: dict[str, str] = {
    "E001": (
        "Two types met where one was expected. Polyglot converts whole numbers of "
        "different widths only when you write `as`, so either add the cast the help "
        "line names or change the annotation."
    ),
    "E002": (
        "A safety check failed. Either the compiler could not prove that a "
        "`#[terminates]` function stops, or a check failed while the program ran "
        "(division by zero, a bad index, a failed assert)."
    ),
    "E003": (
        "The compiler does not support this construct yet. The message names the "
        "construct; rewrite it in a form the message can accept, or leave it out of "
        "this file."
    ),
    "E004": (
        "The generated Rust did not compile. This is a backend problem, not a mistake "
        "in the .poly file: report the Rust error text with the source that produced it."
    ),
    "E005": (
        "Two files include each other, directly or through a chain. Includes are "
        "expanded, so a cycle cannot be expanded. Break one edge of the cycle."
    ),
    "E006": (
        "An included file is not there. The path is resolved relative to the file that "
        "writes the `include`, so check the spelling and the directory."
    ),
    "E007": (
        "The native backend cannot express this pattern. A binding, a literal, or a "
        "wildcard is accepted where an arbitrary pattern is not; split the pattern into "
        "plain bindings."
    ),
    "E008": (
        "A number literal does not fit the type written next to it. Either widen the "
        "type or change the literal."
    ),
    "E018": (
        "A `Gc` value would hold a borrow into ordinary memory. Store an owned "
        "`Gc<T>` instead."
    ),
    "E019": (
        "This variable was declared without a value and may still be empty here. "
        "Give it a value when you declare it, or set it on every path before you "
        "read it."
    ),
    "E009": (
        "A value was used after it was moved, dropped, or while it was borrowed. "
        "Clone it before the move, or finish the borrow before moving it."
    ),
    "E010": (
        "A function holding a lower-rank lock called one with a higher rank. Swap the "
        "ranks, or call a lower-ranked function instead."
    ),
    "E011": (
        "The name in another file is private. Add `pub` to the declaration, or keep "
        "the call inside that file."
    ),
    "E017": ("These units are different. Convert with `as` first."),
    "E016": ("`with` changed a field the base type does not have."),
    "E015": (
        "The trailing block goes into the last parameter, which is not a callable here."
    ),
    "E014": (
        "A guard must exit the scope when it fails. Add `return`, `break`, `continue` "
        "or `panic!` to the else block. This code also appears when `?.` is used on "
        "a value that is not an `Option`: a plain value has nothing to skip."
    ),
    "E012": (
        "Two files export the same name. Write `file::name` to say which one you mean."
    ),
    "E013": (
        "This WASM module has no files, network, clock, or randomness; use the Python "
        "or native backend for that part."
    ),
}

ORDER = tuple(sorted(PLAIN))


def code_of(error: Exception) -> str | None:
    code = getattr(error, "code", None)
    if isinstance(code, str):
        return code
    text = str(error)
    marker = "error["
    if marker in text:
        start = text.index(marker) + len(marker)
        end = text.find("]", start)
        if end > start:
            return text[start:end]
    return None


def explain(error: Exception, lang: str | None = "en") -> list[str]:
    """Return plain-language lines for a diagnostic, or an honest fallback."""
    code = code_of(error)
    text = PLAIN.get(code or "", "")
    if lang not in ("en", "", None):
        from api.i18n import plain as translated_plain

        text = translated_plain(code or "", lang, text)
    if code == "E002" and "termination" in str(error).lower():
        text = (
            "The compiler could not prove that this recursive function stops. It "
            "wants a guard that makes the argument get smaller and stay above a "
            "known floor, such as `n > 0` before the recursive call."
        )
    if not text:
        from api.i18n import label

        return [label(lang, "no_plain")]
    lines = [f"plain: {text}"]
    found = getattr(error, "source_type", None)
    expected = getattr(error, "expected_type", None)
    if found is not None and expected is not None:
        lines.append(f"       this one: {found} where {expected} was expected")
    return lines
