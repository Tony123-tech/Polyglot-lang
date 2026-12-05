"""The `asm!` contract: what a template is allowed to say, and what it may touch.

Inline assembly is the one construct in this language whose *meaning* cannot be
shared across backends: python has no register file at all, and wasm has no
opcode stream, so those two refuse it. The three backends whose output is a host
compiler (c99, zig and native) can all express it, and this module is what keeps
them from drifting apart:

* the template is written in **AT&T syntax** with `{0}`, `{1}` … placeholders, so
  the same text means the same instruction on gcc, zig and rustc;
* operand numbering is outputs first, then inputs, which is the numbering all
  three assemblers already use;
* an output operand is **read-write** (`+r`): its value is in the register before
  the template runs and is written back after, which is the only way `add {1},
  {0}` can be a meaningful statement without a separate `inout` keyword;
* a clobber list may name `cc` (the condition codes) and `memory`, and nothing
  else: a named register clobber would let the template corrupt a register the
  compiler chose for another operand, and the language has no way to pin one.

The translation itself is mechanical and lives in each backend; this module only
parses the call and refuses what the contract does not cover, so every backend
reports the same sentence for the same mistake.
"""

from __future__ import annotations

import platform
import re
from dataclasses import dataclass

from compiler.core.ast_nodes import ArrayExpr, Expr, Ident, LitStr, MacroCall

#: Clobbers a template may declare. `cc` is the flag register, `memory` is "this
#: reads or writes memory the compiler knows about".
ALLOWED_CLOBBERS = frozenset({"cc", "memory"})

#: An instruction with more than this many operands needs a register file the
#: caller cannot see; refuse instead of emitting something that spills.
MAX_OPERANDS = 8

#: The machines whose assembler reads AT&T syntax. aarch64 has no AT&T mode at
#: all: `%rax` and `{0}` name registers that do not exist there, and the same
#: sentence cannot be translated, because the template is the caller's text.
X86_64_MACHINES = frozenset({"x86_64", "amd64"})

_PLACEHOLDER = re.compile(r"\{(\d+)\}")


class AsmError(Exception):
    """A malformed `asm!` call. Backends re-raise it as their own error type."""

    def __init__(self, message: str, line: int | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.line = line


@dataclass(frozen=True)
class AsmForm:
    """One validated `asm!` statement."""

    template: str
    outputs: list[Expr]
    inputs: list[Expr]
    clobbers: list[str]
    line: int

    @property
    def operands(self) -> int:
        return len(self.outputs) + len(self.inputs)

    def template_with(self, render: callable) -> str:
        """Return the template with each `{k}` replaced by `render(k)`."""

        return _PLACEHOLDER.sub(lambda m: render(int(m.group(1))), self.template)


def require_assembler(machine: str | None = None) -> None:
    """Refuse `asm!` on a host whose assembler does not read AT&T syntax.

    The contract is one sentence in one dialect, which is worth keeping only
    while every backend can say it. aarch64 cannot, so the three host-compiler
    backends refuse the call by name on such a host instead of handing the
    assembler text it will reject with a message about `%rax`.
    """
    host = (machine or platform.machine() or "unknown").lower()
    if host not in X86_64_MACHINES:
        raise AsmError(
            f"`asm!` templates are x86-64 AT&T syntax, and this host is "
            f"`{host}`: the instruction text would not assemble there",
            None,
        )


def _string_list(node: Expr, what: str, line: int) -> list[str]:
    if not isinstance(node, ArrayExpr):
        raise AsmError(f"`asm!` wants the {what} as a `[...]` list", line)
    out: list[str] = []
    for elem in node.elems:
        if not isinstance(elem, LitStr):
            raise AsmError(f"`asm!` {what} must be string literals", line)
        out.append(elem.value)
    return out


def parse_asm(call: MacroCall) -> AsmForm:
    """Validate an `asm!` macro call and return its operands.

    The call is `asm!("template", [outputs], [inputs], [clobbers])`; all four
    parts are required, so a forgotten clobber list is a compile error rather
    than an assumption that the template touches nothing.
    """

    if not isinstance(call.args, list) or len(call.args) != 4:
        raise AsmError(  # pylint: disable=raising-format-tuple  # custom exception takes (message, line)
            "`asm!` takes four parts: template, outputs, inputs and clobbers, "
            'as in asm!("mov {1}, {0}", [x], [y], ["cc"])',
            call.line,
        )
    template_node = call.args[0]
    if not isinstance(template_node, LitStr):
        raise AsmError("`asm!` wants the template as a string literal", call.line)
    template = template_node.value

    outputs_node, inputs_node = call.args[1], call.args[2]
    if not isinstance(outputs_node, ArrayExpr):
        raise AsmError("`asm!` wants the outputs as a `[...]` list", call.line)
    if not isinstance(inputs_node, ArrayExpr):
        raise AsmError("`asm!` wants the inputs as a `[...]` list", call.line)
    for operand in outputs_node.elems:
        if not isinstance(operand, Ident):
            raise AsmError(
                "`asm!` writes back into a name, so every output must be a "
                "bound variable, not an expression",
                call.line,
            )
    clobbers = _string_list(call.args[3], "clobbers", call.line)

    operands = len(outputs_node.elems) + len(inputs_node.elems)
    if operands > MAX_OPERANDS:
        raise AsmError(
            f"`asm!` takes at most {MAX_OPERANDS} operands, and this one names "
            f"{operands}: the host assembler would spill them and the language "
            "cannot say which register it chose",
            call.line,
        )

    indexes = {int(m.group(1)) for m in _PLACEHOLDER.finditer(template)}
    for index in sorted(indexes):
        if index >= operands:
            raise AsmError(
                f"`asm!` template uses {{{index}}} but only {operands} "
                f"operand(s) were given",
                call.line,
            )
    if "{" in _PLACEHOLDER.sub("", template) or "}" in _PLACEHOLDER.sub("", template):
        raise AsmError(  # pylint: disable=raising-format-tuple  # custom exception takes (message, line)
            "`asm!` has an unterminated placeholder; write `{0}`, `{1}` …",
            call.line,
        )

    unknown = [c for c in clobbers if c not in ALLOWED_CLOBBERS]
    if unknown:
        raise AsmError(
            f"`asm!` clobber `{unknown[0]}` is not one this language can "
            "promise: name `cc` or `memory`, or declare the register as an "
            "operand instead",
            call.line,
        )
    duplicates = sorted({c for c in clobbers if clobbers.count(c) > 1})
    if duplicates:
        raise AsmError(
            f"`asm!` names `{duplicates[0]}` twice in its clobber list", call.line
        )

    return AsmForm(
        template=template,
        outputs=list(outputs_node.elems),
        inputs=list(inputs_node.elems),
        clobbers=clobbers,
        line=call.line,
    )


def zig_template(form: AsmForm) -> str:
    """Zig names its asm operands, so `{k}` becomes `%[o{k}]` or `%[i{k}]`."""

    def render(index: int) -> str:
        prefix = "o" if index < len(form.outputs) else "i"
        return f"%[{prefix}{index}]"

    return form.template_with(render)
