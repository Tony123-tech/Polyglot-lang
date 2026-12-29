"""Shared backend errors."""

from __future__ import annotations

import re

_INTEGER_TYPE_NAMES = frozenset(
    {
        "i8",
        "i16",
        "i32",
        "i64",
        "i128",
        "isize",
        "u8",
        "u16",
        "u32",
        "u64",
        "u128",
        "usize",
    }
)
_FLOAT_TYPE_NAMES = frozenset({"f32", "f64"})


def _scalar_family(ty: str | None) -> str | None:
    """Group a primitive type into one of the four scalar families.

    A name outside the scalar set (a struct, a collection, a generic parameter)
    returns ``None``, which means "not known well enough to judge" and never
    raises.
    """
    if ty is None:
        return None
    if ty in _INTEGER_TYPE_NAMES or ty in _FLOAT_TYPE_NAMES:
        return "numeric"
    if ty == "bool":
        return "bool"
    if ty in {"String", "str", "char"}:
        return "string"
    return None


def scalar_family_mismatch(source: str | None, expected: str | None) -> bool:
    """Return True when two primitive types cannot be assigned without `as`.

    Integer-to-integer and pointer-width rules are checked separately, before
    this call, so a numeric pair only mismatches here when one side is a float:
    Rust does not convert `f64` to `i64` implicitly either.
    """
    source_family = _scalar_family(source)
    expected_family = _scalar_family(expected)
    if source_family is None or expected_family is None:
        return False
    if source_family == expected_family:
        if source_family != "numeric":
            return False
        return (source in _FLOAT_TYPE_NAMES) != (expected in _FLOAT_TYPE_NAMES)
    return True


def is_numeric_cast(source: str | None, expected: str | None) -> bool:
    """Return True when `as` is a defined conversion between the two types.

    A numeric pair can be written with `as`; `String` to `i64` cannot, and a
    fix hint that suggests it is worse than no hint at all.
    """
    numeric = _INTEGER_TYPE_NAMES | _FLOAT_TYPE_NAMES
    return source in numeric and expected in numeric


def literal_type_name(expr: object) -> str | None:
    """Return the source-level type of a literal node, or None.

    Only literals whose type cannot be widened are mapped. An integer literal
    is left unmapped on purpose: `let n: usize = 5;` is legal, and pinning the
    literal to `i64` first would report a false boundary error.
    """
    from compiler.core.ast_nodes import LitBool, LitChar, LitFloat, LitStr

    if isinstance(expr, LitStr):
        return "String"
    if isinstance(expr, LitBool):
        return "bool"
    if isinstance(expr, LitChar):
        return "char"
    if isinstance(expr, LitFloat):
        return "f64"
    return None


class TranslateError(Exception):
    """Raised when an AST node cannot be translated to the target backend."""

    code = "E003"

    def __init__(
        self,
        msg: str,
        line: int = 0,
        col: int = 0,
        span: tuple[int, int] | None = None,
        *,
        suggestions: list[str] | None = None,
        name: str | None = None,
    ):
        self.msg = msg
        self.name = name or ""
        self.line = line
        self.col = col
        self.span = span
        # R1-5: unknown-name diagnostics carry the closest candidate names so
        # `polyglot explain`, the CLI and the LSP all print the same hint.
        self.suggestions = suggestions or []
        super().__init__(self.format())

    def format(self) -> str:
        at = f"at: line {self.line}, column {self.col}"
        if self.span is not None:
            at += f" (span {self.span[0]}..{self.span[1]})"
        help_text = "change the construct so the backend can lower it"
        if self.suggestions:
            from compiler.core.suggest import suggestion_text

            guess = suggestion_text(self.msg_name(), self.suggestions)
            if guess:
                help_text = guess
        return (
            f"error[{self.code}]: {self.msg}\n"
            f"  reason: {self.msg}\n"
            f"  help: {help_text}\n"
            "  note: the backend could not lower this AST node to the target "
            "language\n"
            f"  {at}"
        )

    def msg_name(self) -> str:
        """The unknown name this diagnostic is about (R1-5)."""
        return getattr(self, "name", "")

    def __str__(self) -> str:
        return self.format()


# Arity table for the compiler-reserved std:fs host seam. Both backends use
# this table so malformed calls produce the same E003 diagnostic and span.
HOST_CALL_ARITIES = {
    "__fs_read_text": 1,
    "__fs_write_text": 2,
    "__fs_read_bytes": 3,
    "__fs_write_bytes": 3,
    "__fs_append_text": 2,
    "__fs_exists": 1,
    "__fs_remove": 1,
    "__fs_create_dir": 1,
    "__fs_metadata_size": 1,
    "__fs_is_file": 1,
    "__fs_is_dir": 1,
    "__time_now_ms": 0,
    "__time_now_ns": 0,
    "__time_monotonic_ms": 0,
    "__time_monotonic_ns": 0,
    "__time_sleep_ms": 1,
    "__http_send": 5,
    "__tcp_exchange": 4,
    "__tls_exchange": 4,
}


def check_host_call_arity(name: str, args, *, line: int, col: int, span=None) -> None:
    """Raise a span-aware E003 error for a malformed host-seam call."""
    expected = HOST_CALL_ARITIES.get(name)
    if expected is None or len(args) == expected:
        return
    plural = "" if expected == 1 else "s"
    raise TranslateError(
        f"{name} expects {expected} argument{plural}, got {len(args)}",
        line,
        col,
        span,
    )


def is_valid_i64_literal(value: str) -> bool:
    """True when a string parses as an i64 literal without overflow.

    Both backends check the same source before the value reaches `int()` or
    Rust's `parse`, so `"nope".parse::<i64>()` is E008 on either lane instead
    of a ValueError on one and a compile error on the other.
    """
    if re.fullmatch(r"[+-]?[0-9]+", value) is None:
        return False
    negative = value.startswith("-")
    digits = value.lstrip("+-").lstrip("0") or "0"
    limit = "9223372036854775808" if negative else "9223372036854775807"
    return len(digits) < len(limit) or (len(digits) == len(limit) and digits <= limit)


class LiteralTypeError(TranslateError):
    """A literal whose type cannot be assigned to the annotated type.

    `let x: i64 = "text";` used to pass the boundary check (the literal's type
    was unknown) and fail at run time inside `_runtime_cast` with a bare
    `TypeError` from `ord()`. Reporting it as E001 at the annotation is both
    the Rust rule and the only place the source span is still available.
    """

    code = "E001"

    def __init__(
        self,
        source_type: str,
        expected_type: str,
        line: int,
        col: int,
        span: tuple[int, int] | None = None,
    ) -> None:
        self.source_type = source_type
        self.expected_type = expected_type
        msg = f"type mismatch: found {source_type}, expected {expected_type}"
        super().__init__(msg, line, col, span)

    def format(self) -> str:
        at = f"at: line {self.line}, column {self.col}"
        if self.span is not None:
            at += f" (span {self.span[0]}..{self.span[1]})"
        return (
            f"error[{self.code}]: {self.msg}\n"
            f"  reason: {self.msg}\n"
            "  help: make the literal and the annotation the same type\n"
            "  note: a literal is not converted implicitly; `as` only covers "
            "conversions the language defines\n"
            f"  {at}"
        )


class TraitBoundError(TranslateError):
    """A struct used where the language requires a trait it never derived.

    `a < b` on a plain struct and `HashMap<K, V>` with K unhashable both used
    to compile and then fail at run time as a bare `TypeError` with no source
    position. Rust refuses both at compile time, so this is E001 at the
    expression that needs the trait, with the derive named in the help line.
    """

    code = "E001"

    def __init__(
        self,
        msg: str,
        line: int,
        col: int,
        hint: str,
        span: tuple[int, int] | None = None,
    ) -> None:
        self.hint = hint
        super().__init__(msg, line, col, span)

    def format(self) -> str:
        at = f"at: line {self.line}, column {self.col}"
        if self.span is not None:
            at += f" (span {self.span[0]}..{self.span[1]})"
        return (
            f"error[{self.code}]: {self.msg}\n"
            f"  reason: {self.msg}\n"
            f"  help: {self.hint}\n"
            "  note: a derived trait is promised by the struct's `#[derive(..)]`; "
            "the python lane no longer guesses at run time\n"
            f"  {at}"
        )


class UnsupportedNativePatternError(TranslateError):
    """Raised when a source pattern cannot be represented by stable Rust."""

    code = "E007"


def reject_pattern_macro(pattern) -> None:
    """Reject a parsed macro pattern with the shared E007 diagnostic.

    Macro patterns are parsed for tooling, but neither backend lowers them:
    Python cannot evaluate an arbitrary macro token stream and native Rust
    cannot guarantee it compiles in a generated crate. Both backends call this
    helper so callers see the same code, message and source span.
    """
    raise UnsupportedNativePatternError(
        f"pattern macro {pattern.path}! is not supported",
        pattern.line,
        pattern.col,
        getattr(pattern, "span", None),
    )


class InvalidIntegerParseLiteralError(Exception):
    """Raised when a literal receiver cannot parse as a native integer."""

    code = "E008"

    def __init__(
        self,
        value: str,
        line: int,
        col: int,
        span: tuple[int, int] | None = None,
    ) -> None:
        self.value = value
        self.line = line
        self.col = col
        self.span = span
        super().__init__(self.format())

    def format(self) -> str:
        at = f"at: line {self.line}, column {self.col}"
        if self.span is not None:
            at += f" (span {self.span[0]}..{self.span[1]})"
        msg = f"invalid integer parse literal: {self.value}"
        return (
            f"error[{self.code}]: {msg}\n"
            f"  reason: {msg}\n"
            f"  help: provide a valid integer literal\n"
            f"  note: {self.__class__.__name__}\n"
            f"  {at}"
        )

    def __str__(self) -> str:
        return self.format()


class RoundOneError(TranslateError):
    """Base for the five round-1 surfaces: guard, chains, blocks, units."""

    code = "E003"
    help_text = "change the construct so the backend can lower it"
    note_text = "round 1 surface"

    def format(self) -> str:
        at = f"at: line {self.line}, column {self.col}"
        if self.span is not None:
            at += f" (span {self.span[0]}..{self.span[1]})"
        return (
            f"error[{self.code}]: {self.msg}\n"
            f"  reason: {self.msg}\n"
            f"  help: {self.help_text}\n"
            f"  note: {self.note_text}\n"
            f"  {at}"
        )

    def __str__(self) -> str:
        return self.format()


class GuardError(RoundOneError):
    """`guard` misuse (R1-1)."""

    code = "E014"
    help_text = "end the else block with return, break, continue or panic!"
    note_text = "a guard must leave the enclosing scope when it fails"


class OptionalChainSubjectError(RoundOneError):
    """`?.` applied to a subject that is not an `Option` (R1-1).

    The spec pairs this with the `guard` rule under E014: both are R1-1 forms
    whose operand does not fit the form, and both are refused where the operand
    is still named.
    """

    code = "E014"
    help_text = "use `.` for a plain value, or wrap it: `Option::Some(value)`"
    note_text = (
        "`?.` steps through an `Option`; a plain subject has nothing to step through"
    )


class TryOnOptionError(RoundOneError):
    """`?` applied to an `Option` (R1-1).

    `?` early-returns a `Result`; the Python lane has no equivalent
    Option-returning wrapper yet. Silently lowering it to `.__try__` produced
    ``AttributeError: '_Option' object has no attribute '__try__'`` at run
    time, so the form is refused at check time instead.
    """

    code = "E014"
    help_text = "use `guard let Some(v) = value else { ... }` or `match`"
    note_text = "`?` unwraps a `Result`; it does not unwrap an `Option`"


class CallableArgError(RoundOneError):
    """Trailing block and `&.name` misuse (R1-2)."""

    code = "E015"
    help_text = "pass the closure where the signature declares it"
    note_text = "the last parameter of the call is not a callable"


class UpdateExtensionError(RoundOneError):
    """`with` and `#[extend]` misuse (R1-3)."""

    code = "E016"
    help_text = "name a field that exists on the base struct"
    note_text = "record update needs a struct base and known fields"


class UnitMismatchError(RoundOneError):
    """Units of measure mismatch (R1-4)."""

    code = "E017"
    help_text = "convert with `as` before combining different units"
    note_text = "units are part of the type and never convert implicitly"


class OptionalChainMemberError(RoundOneError):
    """A chain step names a member the value it reached does not carry (R1-1).

    Distinct from an absent optional step: `a?.b` answers `None` when `b` is
    missing from the payload, but `a?.m()` naming a method that does not exist
    is a defect, so it keeps E003 instead of passing for a `None`.
    """

    code = "E003"
    help_text = "check the member name against the value's methods and fields"
    note_text = "a chain step resolves on the value the chain has reached"
