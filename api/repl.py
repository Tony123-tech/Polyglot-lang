"""The interactive session.

Each line is compiled by the same front end as the rest of the tool and run
against a namespace that survives between lines, so `let x = 1;` then
`x + 1` works. There is no `eval` of Python here: every statement goes through
the lexer, the parser, and the Python translator before anything runs, and a
line that fails those stages prints a diagnostic and leaves the session intact.

Two honest limits, stated here so they are not mistaken for bugs:

* Translation is per line. A binding's type is inferred from that line alone,
  so a later line cannot use type-directed lowering that depended on an
  annotation far above. The Python backend is dynamic, so this shows up only in
  diagnostics, never in wrong values.
* Ownership is checked per line, against that line alone. A value moved on one
  line and used on a later one is not tracked across the gap. The REPL is a
  scratchpad, not a checker; `polyglot check` is the checker.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Callable

from compiler.core.lexer import LexError, lex
from compiler.core.parser import ParseError, parse

_WRAPPER_HEAD = "fn __repl() -> i64 {\n"
# Names that would be a route back into Python itself. The session executes
# translated code, so a bare `eval("...")` or `__import__("os")` would run
# whatever it was given; those spellings are refused before compilation rather
# than trusted to fail.
_PYTHON_ONLY = frozenset(
    {
        "eval",
        "exec",
        "compile",
        "open",
        "input",
        "globals",
        "locals",
        "vars",
        "getattr",
        "setattr",
        "delattr",
        "breakpoint",
        "memoryview",
        "object",
        "super",
        "exit",
        "quit",
        "help",
        "importlib",
        "subprocess",
        "builtins",
    }
)

_WRAPPER_TAIL = "\n    0\n}\n"
_VALUE_NAME = "__repl_value"
_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


def _fresh_namespace() -> dict:
    """The namespace a normal `run` gets, minus the program's own definitions."""
    from backends.python.translator import Translator

    namespace = Translator().compile_rust(_dummy_program())
    namespace["__name__"] = "_polyglot_repl"
    return namespace


def _dummy_program():
    return parse(lex("fn main() -> i64 { 0 }\n"))


def _refused_name(line: str) -> str | None:
    """Return the first spelling that would reach Python directly."""
    if "__" in line:
        for word in _IDENTIFIER.findall(line):
            if "__" in word:
                return word
        return "__"
    for word in _IDENTIFIER.findall(line):
        if word in _PYTHON_ONLY:
            return word
    return None


def _looks_like_expression(line: str) -> bool:
    stripped = line.strip()
    if not stripped:
        return False
    return not stripped.endswith((";", "{", "}"))


def _rebase(error: BaseException, head_len: int, text: str) -> None:
    """Move a wrapper-relative location back onto the line the user typed."""
    # Keep the wrapper coordinates so the embedded "at L:C" in a parser
    # message can be rewritten to the ones the user will see.
    raw_line = getattr(error, "line", None)
    raw_col = getattr(error, "col", None)
    if isinstance(raw_line, int) and isinstance(raw_col, int):
        error._wrapper_at = f"{raw_line}:{raw_col}"
    for attr in ("line",):
        value = getattr(error, attr, None)
        if isinstance(value, int) and value >= 2:
            setattr(error, attr, value - 1)
    for attr in ("col", "source_col"):
        value = getattr(error, attr, None)
        if isinstance(value, int) and value > head_len:
            setattr(error, attr, value - head_len)
    span = getattr(error, "span", None)
    if isinstance(span, (tuple, list)) and len(span) == 2:
        try:
            start, end = int(span[0]) - head_len, int(span[1]) - head_len
        except (TypeError, ValueError):
            return
        if 0 <= start <= end:
            error.span = start, end
            # The reported column is often the statement start rather than the
            # offending token; the span is exact, so derive the location from it.
            from api.frames import offset_to_line_col

            line, column = offset_to_line_col(text, start)
            if hasattr(error, "line"):
                error.line = line
            if hasattr(error, "col"):
                error.col = column + 1
    move_span = getattr(error, "move_span", None)
    if isinstance(move_span, (tuple, list)) and len(move_span) == 2:
        try:
            start, end = int(move_span[0]) - head_len, int(move_span[1]) - head_len
        except (TypeError, ValueError):
            return
        if 0 <= start <= end:
            error.move_span = start, end


class ReplSession:
    """Compile one line at a time into a namespace that keeps its bindings."""

    def __init__(
        self,
        *,
        out: Callable[[str], None] = print,
        err: Callable[[str], None] | None = None,
    ) -> None:
        self.out = out
        if err is None:
            import sys

            self.err = lambda text: print(text, file=sys.stderr)
        else:
            self.err = err
        self.namespace = _fresh_namespace()
        self.lines: list[str] = []

    # -- compilation ------------------------------------------------------
    def _translate(self, line: str) -> list[ast.stmt]:
        from backends.python.translator import Translator

        expression = _looks_like_expression(line)
        body = f"let {_VALUE_NAME} = {line};" if expression else line
        source = _WRAPPER_HEAD + body + _WRAPPER_TAIL
        program = parse(lex(source))
        module = Translator().translate_program(
            program, extra_names=frozenset(self.namespace)
        )
        function = next(
            node
            for node in module.body
            if isinstance(node, ast.FunctionDef) and node.name == "__repl"
        )
        statements = list(function.body)
        if statements and isinstance(statements[-1], ast.Return):
            # The wrapper's own `0`; it is not part of what the user typed.
            statements.pop()
        return ast.fix_missing_locations(ast.Module(body=statements, type_ignores=[]))

    def _execute(self, module: ast.Module) -> None:
        code = compile(module, "<polyglot-repl>", "exec")
        exec(code, self.namespace)  # noqa: S102 - the source was checked above

    # -- public -----------------------------------------------------------
    def load(self, path: str) -> bool:
        """Compile a whole file into the session namespace.

        Only declarations are executed: a `main` in the file becomes a callable
        in the namespace rather than a run, because loading a file to poke at
        its functions should not also run the program.
        """
        from compiler.core.include_expander import load_program

        try:
            program = load_program(path)
            from backends.python.translator import Translator

            module = Translator().translate_program(
                program, extra_names=frozenset(self.namespace)
            )
            module = ast.fix_missing_locations(module)
            self._execute(module)
        except Exception as error:
            self.err(f"error: could not load {path}: {type(error).__name__}: {error}")
            return False
        self.lines.append(f"load {path}")
        return True

    def feed(self, line: str) -> bool:
        """Compile and run one line. Return False only when it failed."""
        if not line.strip():
            return True
        refused = _refused_name(line)
        if refused is not None:
            self.err(
                f"error: `{refused}` is not available in the session; "
                "the repl only runs Polyglot"
            )
            return False
        try:
            module = self._translate(line)
        except (LexError, ParseError) as error:
            _rebase(error, len(_WRAPPER_HEAD), line)
            self._report(error, line)
            return False
        except Exception as error:
            _rebase(error, len(_WRAPPER_HEAD), line)
            self._report(error, line)
            return False

        had_value = _VALUE_NAME in self.namespace
        try:
            self._execute(module)
        except Exception as error:
            self.err(f"runtime error: {type(error).__name__}: {error}")
            return False
        if _looks_like_expression(line):
            value = self.namespace.pop(_VALUE_NAME)
            self.out(repr(value))
        elif had_value:
            self.namespace.pop(_VALUE_NAME, None)
        self.lines.append(line)
        return True

    def _report(self, error: BaseException, line: str) -> None:
        import re

        from api.cli import _format_five_line
        from api.frames import code_frame, ownership_frames

        block = _format_five_line(error)
        wrapper_at = getattr(error, "_wrapper_at", None)
        line_no = getattr(error, "line", None)
        col_no = getattr(error, "col", None)
        if wrapper_at and isinstance(line_no, int) and isinstance(col_no, int):
            block = block.replace(f"at {wrapper_at}", f"at {line_no}:{col_no}")
            block = re.sub(r"at \d+:\d+", f"at {line_no}:{col_no}", block, count=1)
        self.err(block)
        text = line
        frames = ""
        if getattr(error, "code", None) == "E009":
            frames = ownership_frames(error, text)
        else:
            span = getattr(error, "span", None)
            if isinstance(span, (tuple, list)) and len(span) == 2:
                frames = code_frame(text, int(span[0]), int(span[1]))
        if frames:
            self.err(frames)


def repl_loop(stdin=None, stdout=None, load=None, history=None) -> int:
    """Read lines from stdin until EOF; a failing line does not end the session."""
    import sys

    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    session = ReplSession(out=lambda text: print(text, file=stdout))
    for path in load or []:
        if not session.load(str(path)):
            return 2
    interactive = getattr(stdin, "isatty", lambda: False)()
    if interactive:
        print("polyglot repl — one statement per line, Ctrl-D to leave", file=stdout)
    if history:
        print(f"history: appending to {history}", file=stdout)
    while True:
        if interactive:
            stdout.write("poly> ")
            stdout.flush()
        line = stdin.readline()
        if not line:
            if interactive:
                print(file=stdout)
            return 0
        text = line.rstrip("\n")
        if history and text.strip():
            try:
                with open(history, "a", encoding="utf-8") as handle:
                    handle.write(text + "\n")
            except OSError as error:
                print(f"error: cannot write {history}: {error}", file=stdout)
                history = None
        session.feed(text)
