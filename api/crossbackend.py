"""Cross-backend auto-fix probe for `polyglot fix --cross-backend` (item 21).

When the Python backend accepts and runs a file but the native backend rejects
it, the difference is reported with the native code and one concrete next move.
The table is small on purpose: advice that has not been verified against the
native translator is not advice.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Suggestion:
    code: str
    message: str
    advice: str


_RULES: tuple[tuple[str, str, str], ...] = (
    (
        "E007",
        "pattern",
        "Reject the pattern in the native build or rewrite it as `if let` arms over the same variant; "
        "the Python matcher accepts more pattern forms than the generated Rust can lower.",
    ),
    (
        "E003",
        "not supported",
        "Bind the intermediate value to a `let` and call from there. The Python translator lowers a few "
        "expression forms the native translator does not.",
    ),
    (
        "E009",
        "move",
        "Insert `.clone()` at the move site; `polyglot fix` already offers that edit for the Python lane.",
    ),
    (
        "E001",
        "type",
        "Add an explicit `as` cast at the boundary; neither backend converts integer widths implicitly.",
    ),
    (
        "E004",
        "rust",
        "This is a lowering bug in the toolchain, not a source rewrite: report the file and the generated "
        "Rust fragment together.",
    ),
)


def classify(code: str | None, message: str) -> Suggestion:
    text = (message or "").lower()
    for rule_code, needle, advice in _RULES:
        if code == rule_code and needle in text:
            return Suggestion(code, message, advice)
    if code:
        return Suggestion(
            code, message, "No verified rewrite for this native diagnostic."
        )
    return Suggestion("?", message, "No verified rewrite for this native diagnostic.")


@dataclass(frozen=True)
class Probe:
    python_ok: bool
    native_ok: bool
    suggestion: Suggestion | None
    note: str = ""
    unavailable: bool = False

    @property
    def differs(self) -> bool:
        return self.python_ok and not self.native_ok and not self.unavailable


def probe(program, run_python, compile_native) -> Probe:
    """Both callables are injected so the classifier is testable without cargo."""
    try:
        run_python(program)
    except Exception as error:
        return Probe(False, False, None, f"Python backend failed: {error}")
    try:
        compile_native(program)
    except FileNotFoundError:
        return Probe(
            True,
            False,
            None,
            "native toolchain unavailable; nothing was compared",
            True,
        )
    except Exception as error:
        code = getattr(error, "code", None) or getattr(error, "error_code", None)
        return Probe(True, False, classify(code, str(error)))
    return Probe(True, True, None, "both backends accept the file")


def render(result: Probe) -> list[str]:
    lines = [f"python: {'runs' if result.python_ok else 'fails'}"]
    if result.unavailable:
        lines.append("native: unavailable")
    else:
        lines.append(f"native: {'accepts' if result.native_ok else 'rejects'}")
    if result.note:
        lines.append(result.note)
    if result.suggestion is not None:
        lines.append(f"native code: {result.suggestion.code}")
        lines.append(f"suggested rewrite: {result.suggestion.advice}")
    elif result.python_ok and result.native_ok:
        lines.append("no cross-backend difference to fix")
    return lines
