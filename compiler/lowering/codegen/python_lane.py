"""The Python lane: shared IR -> one Python module.

Types are erased here; the lane reads ``Expr.ty`` only to pick the right
runtime helper (an `Option` method call versus a `str` one).  Every surface
feature is emitted from the IR node that names it, so a `?.` in the source is
:class:`ir.EOptChain` here and `_pl_chain(...)` in the output, not a rewrite
invented inside this file.
"""

from __future__ import annotations

from compiler.lowering import ir as irl
from compiler.lowering.codegen.base import (
    Emitter,
    Lane,
    cast_factor,
    py_string,
    unit_scales,
)
from compiler.lowering.types import Ty

INTEGER_KINDS = frozenset(
    {
        "i8",
        "i16",
        "i32",
        "i64",
        "i128",
        "u8",
        "u16",
        "u32",
        "u64",
        "u128",
        "isize",
        "usize",
    }
)

Prelude = '''import math as _pl_math
import sys as _pl_sys


class _pl_Opt:
    """`Option<T>`: a presence flag plus a payload, never `None` itself."""
    __slots__ = ("some", "value")

    def __init__(self, some, value=None):
        self.some = some
        self.value = value

    def __repr__(self):
        return "Some(%r)" % (self.value,) if self.some else "None"

    def __eq__(self, other):
        if not isinstance(other, _pl_Opt):
            return NotImplemented
        return (self.some, self.value) == (other.some, other.value)

    def __hash__(self):
        return hash((self.some, self.value))

    def is_some(self):
        return self.some

    def is_none(self):
        return not self.some

    def __bool__(self):
        # `guard opt` and `if opt` ask "is it there", not "is the wrapper
        # truthy": an object with no __bool__ is always true.
        return self.some

    def unwrap(self):
        if not self.some:
            raise RuntimeError("unwrap on a None Option")
        return self.value

    def expect(self, message):
        if not self.some:
            raise RuntimeError(message)
        return self.value

    def unwrap_or(self, default):
        return self.value if self.some else default

    def unwrap_or_else(self, fn):
        return self.value if self.some else fn()

    def ok_or(self, error):
        return _pl_Ok(self.value) if self.some else _pl_Err(error)

    def map(self, fn):
        return _pl_some(fn(self.value)) if self.some else _pl_NONE


class _pl_Res:
    """`Result<T, E>`: `ok` says which payload is live."""
    __slots__ = ("_ok", "value")

    def __init__(self, ok, value=None):
        self._ok = ok
        self.value = value

    def __repr__(self):
        return ("Ok(%r)" if self._ok else "Err(%r)") % (self.value,)

    def __eq__(self, other):
        if not isinstance(other, _pl_Res):
            return NotImplemented
        return (self._ok, self.value) == (other._ok, other.value)

    def __hash__(self):
        return hash((self._ok, self.value))

    def is_ok(self):
        return self._ok

    def is_err(self):
        return not self._ok

    def __bool__(self):
        return self._ok

    def unwrap(self):
        if not self._ok:
            raise RuntimeError("unwrap on an Err: %r" % (self.value,))
        return self.value

    def expect(self, message):
        if not self._ok:
            raise RuntimeError(message)
        return self.value

    def unwrap_or(self, default):
        return self.value if self._ok else default

    def ok(self):
        return _pl_some(self.value) if self._ok else _pl_NONE


_pl_NONE = _pl_Opt(False)


def _pl_some(value):
    return _pl_Opt(True, value)


def _pl_ok(value):
    return _pl_Res(True, value)


def _pl_err(value):
    return _pl_Res(False, value)


def _pl_fold(fn, seq, init):
    """`Iterator::fold`: the accumulator is the callback's first argument."""
    total = init
    for item in seq:
        total = fn(total, item)
    return total


def _pl_filter(fn, seq):
    return [item for item in seq if fn(item)]


def _pl_map(fn, seq):
    return [fn(item) for item in seq]


def _pl_flat_map(fn, seq):
    return [inner for item in seq for inner in fn(item)]


def _pl_intersperse(sep, seq):
    """`intersperse`: the separator between neighbours, never around them."""
    out = []
    for item in seq:
        if out:
            out.append(sep)
        out.append(item)
    return out


def _pl_wrap(value, bits, signed):
    """Reduce an integer to a declared width, the way a machine register does.

    Python integers are arbitrary precision, so a lane that leaves `i8 + 1` as
    128 disagrees with C and Zig, which wrap to -128.  This is the one place
    that reduction happens, keyed by the width the IR carries.
    """
    value &= (1 << bits) - 1
    if signed and value >> (bits - 1):
        value -= 1 << bits
    return value


def _pl_div(left, right):
    """Rust integer `/`: truncate toward zero, not Python's floor."""
    if isinstance(left, float) or isinstance(right, float):
        return left / right
    quotient = abs(left) // abs(right)
    return quotient if (left < 0) == (right < 0) else -quotient


def _pl_fdiv(left, right):
    """IEEE float `/`: never raises, and 90 / 0.0 is `inf`, as in every ABI."""
    try:
        return left / right
    except ZeroDivisionError:
        if left != left or left == 0.0:
            return float("nan")
        negative = (left < 0) != (str(right).startswith("-"))
        return float("-inf") if negative else float("inf")


def _pl_mod(left, right):
    """Rust `%`: the remainder keeps the dividend's sign, and is NaN on 0."""
    if isinstance(left, float) or isinstance(right, float):
        try:
            return _pl_math.fmod(left, right)
        except ValueError:
            return float("nan")
    return left - _pl_div(left, right) * right

def _pl_chr(code):
    if code < 0 or code > 0x10FFFF or 0xD800 <= code <= 0xDFFF:
        return ""
    return chr(code)



class _pl_ModuleProxy:
    def __getattr__(self, name):
        return globals()[name]


str_utils = _pl_ModuleProxy()
json_text = _pl_ModuleProxy()



def _pl_rfind(value, needle):
    position = value.rfind(needle)
    if position < 0:
        return _pl_NONE
    return _pl_some(len(value[:position].encode("utf-8")))



def _pl_find(value, needle):
    position = value.find(needle)
    if position < 0:
        return _pl_NONE
    return _pl_some(len(value[:position].encode("utf-8")))



def _pl_lines(value):
    if not value:
        return []
    lines = value.split("\\n")
    if lines and lines[-1] == "":
        lines.pop()
    for index in range(len(lines) - 1):
        lines[index] = lines[index].removesuffix("\\r")
    return lines



def _pl_split_once(value, separator, reverse=False):
    position = value.rfind(separator) if reverse else value.find(separator)
    if position < 0:
        return _pl_NONE
    return _pl_some((value[:position], value[position + len(separator):]))



def _pl_trim_matches(value, pred):
    """Rust `str::trim_matches` with a predicate over chars."""
    start = 0
    end = len(value)
    while start < end and pred(value[start]):
        start += 1
    while end > start and pred(value[end - 1]):
        end -= 1
    return value[start:end]




def _pl_method(obj, name, args):
    """Call a language method on the value a chain step reached.

    A `?.` step reads the member off the value the chain has reached, and
    Python's own attributes are not the language's methods: `s.len()` is
    `len(s)` here, and `xs.first()` answers an `Option`. Reading the attribute
    directly made `xs?.len()` a `AttributeError: 'list' object has no attribute
    'len'` on a program whose dotted `xs.len()` ran. The step goes through this
    table so a chain and a dotted call reach the same rune.
    """
    if isinstance(obj, str):
        if name == "len":
            return len(obj)
        if name == "count":
            return obj.count(args[0]) if args else len(obj)
        if name == "to_upper":
            return obj.upper()
        if name == "to_lower":
            return obj.lower()
        if name == "trim":
            return obj.strip()
        if name == "trim_start":
            return obj.lstrip()
        if name == "trim_end":
            return obj.rstrip()
        if name == "contains":
            return args[0] in obj
        if name == "starts_with":
            return obj.startswith(args[0])
        if name == "ends_with":
            return obj.endswith(args[0])
        if name == "chars":
            return list(obj)
        if name == "split":
            return obj.split(args[0])
        if name == "replace":
            return obj.replace(args[0], args[1])
        if name == "repeat":
            return obj * args[0]
        if name in {"clone", "to_owned", "to_string"}:
            return obj
    if isinstance(obj, (list, tuple)):
        if name == "len":
            return len(obj)
        if name == "is_empty":
            return not obj
        if name == "first":
            return _pl_some(obj[0]) if obj else _pl_NONE
        if name == "last":
            return _pl_some(obj[-1]) if obj else _pl_NONE
        if name == "get":
            index = args[0] if args else 0
            if 0 <= index < len(obj):
                return _pl_some(obj[index])
            return _pl_NONE
        if name in {"clone", "into_iter", "iter"}:
            return obj
        if name == "sum":
            return sum(obj)
        if name == "contains":
            return args[0] in obj
    if not hasattr(obj, name):
        raise AttributeError(
            "%r is not a method on %s" % (name, type(obj).__name__)
        )
    return getattr(obj, name)(*args)


def _pl_chain(base, steps):
    """`a?.b?.m(x)?[i]`: the value at the first absent step is None."""
    current = base
    if isinstance(current, _pl_Opt):
        if not current.some:
            return _pl_NONE
        current = current.value
    for kind, payload in steps:
        if current is None:
            return _pl_NONE
        if isinstance(current, _pl_Opt):
            if not current.some:
                return _pl_NONE
            current = current.value
        if kind == "field":
            if not hasattr(current, payload):
                raise AttributeError(
                    "%r is not a field on %s" % (payload, type(current).__name__)
                )
            current = getattr(current, payload)
        elif kind == "index":
            if isinstance(current, (list, tuple)) and isinstance(payload, int):
                if payload < 0 or payload >= len(current):
                    return _pl_NONE
            try:
                current = current[payload]
            except (IndexError, KeyError, TypeError):
                return _pl_NONE
        else:
            name, args = payload
            current = _pl_method(current, name, args)
        if isinstance(current, _pl_Opt):
            if not current.some:
                return _pl_NONE
            current = current.value
    if current is None:
        return _pl_NONE
    return _pl_some(current)


def _pl_with(obj, **changes):
    """`expr with { field: value }`: a copy, listed fields replaced."""
    import copy

    new = copy.copy(obj)
    for key, value in changes.items():
        if not hasattr(obj, key):
            raise AttributeError("%r is not a field on %s" % (key, type(obj).__name__))
        setattr(new, key, value)
    return new


def _pl_show(value):
    """`{}` formatting: the language spells bools `true`/`false`, Python does not."""
    if value is True:
        return "true"
    if value is False:
        return "false"
    return str(value)


def _pl_debug(value):
    """`{:?}` formatting: quotes on strings, `true`/`false`, lists in brackets."""
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return '"' + value.replace(chr(92), chr(92) * 2).replace('"', chr(92) + '"') + '"'
    if isinstance(value, list):
        return "[" + ", ".join(_pl_debug(item) for item in value) + "]"
    if isinstance(value, _pl_Opt):
        return "Some(" + _pl_debug(value.value) + ")" if value.some else "None"
    if isinstance(value, _pl_Res):
        return ("Ok(" if value._ok else "Err(") + _pl_debug(value.value) + ")"
    slots = getattr(type(value), "__slots__", None)
    if slots:
        inner = ", ".join(name + ": " + _pl_debug(getattr(value, name)) for name in slots)
        return type(value).__name__ + " { " + inner + " }"
    return repr(value)


def _pl_format(value, spec):
    """One `{...}` slot: `spec` is what followed the colon, if anything."""
    if spec.startswith(":"):
        spec = spec[1:]
    if not spec:
        return _pl_show(value)
    if spec == "?":
        return _pl_debug(value)
    if isinstance(value, int) and not isinstance(value, bool):
        try:
            return format(value, spec)
        except (TypeError, ValueError):
            pass
    try:
        return format(_pl_show(value), spec)
    except (TypeError, ValueError):
        return _pl_show(value)


def _pl_fmt(template, *args):
    """`println!` formatting: `{}`/`{name}`/`{:spec}` take the next argument."""
    if not args:
        # `println!("{}")` with nothing to substitute keeps the braces verbatim,
        # `{{` included: the reference only runs `format` when it has arguments.
        return template
    out = []
    index = 0
    arg = 0
    while index < len(template):
        char = template[index]
        if char == "{" and template[index:index + 2] == "{{":
            out.append("{")
            index += 2
        elif char == "}" and template[index:index + 2] == "}}":
            out.append("}")
            index += 2
        elif char == "{":
            close = template.find("}", index)
            if close < 0:
                out.append(char)
                index += 1
                continue
            spec = template[index + 1:close]
            value = args[arg] if arg < len(args) else ""
            arg += 1
            out.append(_pl_format(value, spec))
            index = close + 1
        else:
            out.append(char)
            index += 1
    return "".join(out)



class _pl_Propagate(Exception):
    """Carries what `?` wants to return: an Err payload or an absent Option."""

    def __init__(self, value, option):
        self.value = value
        self.option = option


class _pl_Raised(Exception):
    """Carries a `raise` payload until a `catch` handler claims it."""

    def __init__(self, value):
        self.value = value


def _pl_try(container):
    if isinstance(container, _pl_Opt):
        if not container.some:
            raise _pl_Propagate(None, True)
        return container.value
    if not container._ok:
        raise _pl_Propagate(container.value, False)
    return container.value


def _pl_try_option(container):
    if not container.some:
        raise _pl_Propagate(None, True)
    return container.value


def _pl_try_result(container):
    if not container._ok:
        raise _pl_Propagate(container.value, False)
    return container.value


def _pl_exit_err(value):
    """A written-out `return Err(..)`: an error exit, so `errdefer` runs.

    The reference runs a function's `errdefer` whenever it leaves with an Err,
    and `?` is not the only way out -- `Err("bad")` in tail position is the
    other one. Raising `_pl_Propagate` puts that exit on the single path the
    handler already owns, rather than copying the cleanup into every return.
    """
    if isinstance(value, _pl_Res) and not value._ok:
        raise _pl_Propagate(value.value, False)
    return value


def _pl_assert(condition, message):
    if not condition:
        raise AssertionError(message)


def _pl_iter(value):
    """The thing a `for` walks: a container, or the zero-or-one of an Option."""
    if isinstance(value, _pl_Opt):
        return [] if not value.some else _pl_iter(value.value)
    if isinstance(value, _pl_Res):
        return [] if not value._ok else _pl_iter(value.value)
    if value is None:
        return []
    return value


def _pl_resume(gen):
    """`g.resume()`: the next yielded value, or None once the frame is done."""
    try:
        return _pl_some(next(gen))
    except StopIteration:
        return _pl_NONE


def _pl_send(gen, value):
    """`g.send(v)`: resume with *v* as the value of the suspended `yield`."""
    try:
        return _pl_some(gen.send(value))
    except StopIteration:
        return _pl_NONE


import asyncio as _pl_asyncio
import inspect as _pl_inspect


def _pl_block_on(value):
    """Drive a coroutine to completion on a private event loop."""
    if not _pl_inspect.iscoroutine(value):
        return value
    try:
        _pl_asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError(
            "`block_on` cannot run inside an event loop; await the value instead"
        )
    loop = _pl_asyncio.new_event_loop()
    try:
        return loop.run_until_complete(value)
    finally:
        loop.close()


async def sleep_ms(ms: int):
    """A language-level timer: `sleep_ms(ms)` is a future."""
    await _pl_asyncio.sleep(max(0, ms) / 1000.0)


def spawn(future):
    """Put a future on the current loop and hand back its handle."""
    try:
        loop = _pl_asyncio.get_running_loop()
    except RuntimeError:
        loop = None
    if loop is None:
        if _pl_inspect.iscoroutine(future):
            future.close()
        raise RuntimeError(
            "`spawn` needs an event loop: call it inside `block_on` or `join!`"
        ) from None
    if _pl_inspect.iscoroutine(future):
        return _pl_asyncio.ensure_future(future, loop=loop)
    if _pl_inspect.isawaitable(future):
        return _pl_asyncio.ensure_future(future, loop=loop)
    raise RuntimeError("`spawn` needs a future, not a settled value")


async def timeout(ms, future):
    """`timeout(ms, future)` bounds how long a frame waits for a future."""
    if not _pl_inspect.isawaitable(future):
        raise RuntimeError("`timeout` needs a future, not a settled value")
    budget = max(0, ms) / 1000.0
    try:
        value = await _pl_asyncio.wait_for(future, budget)
    except _pl_asyncio.TimeoutError:
        return _pl_err(f"timed out after {max(0, ms)} ms")
    return _pl_ok(value)


async def yield_now():
    """Give the event loop a chance to resume another frame."""
    await _pl_asyncio.sleep(0)


async def _pl_select(arms):
    """Wait for the first of several futures and run its handler."""
    tasks = [_pl_asyncio.ensure_future(pair[0]) for pair in arms]
    done, _pending = await _pl_asyncio.wait(tasks, return_when=_pl_asyncio.FIRST_COMPLETED)
    winner = next(index for index, task in enumerate(tasks) if task in done)
    for index, task in enumerate(tasks):
        if index != winner:
            task.cancel()
    return arms[winner][1](tasks[winner].result())


block_on = _pl_block_on


def _pl_join(*values):
    """Run every future to completion on one loop and return their results."""
    coros = [v for v in values if _pl_inspect.iscoroutine(v)]
    if not coros:
        return list(values)
    if len(coros) != len(values):
        for extra in coros:
            extra.close()
        raise RuntimeError("`join!` needs a future in every position")
    try:
        _pl_asyncio.get_running_loop()
    except RuntimeError:
        pass
    else:
        raise RuntimeError("`join!` cannot run inside an event loop")

    async def gather_all():
        return list(await _pl_asyncio.gather(*values))

    loop = _pl_asyncio.new_event_loop()
    try:
        return loop.run_until_complete(gather_all())
    finally:
        loop.close()


'''


def _slot_count(template: str) -> int:
    """How many `{..}` fields a format string has; `{{`/`}}` are literals."""
    count = 0
    index = 0
    while index < len(template):
        char = template[index]
        if char == "{" and template.startswith("{{", index):
            index += 2
            continue
        if char == "}" and template.startswith("}}", index):
            index += 2
            continue
        if char == "{":
            close = template.find("}", index)
            if close > 0:
                count += 1
                index = close + 1
                continue
        index += 1
    return count


#: Features the lane emits from the shared IR, one line each.
CAPABILITIES = {
    "functions": "params, recursion, explicit returns",
    "scalars": "i64/bool/f64/char/str literals and operators",
    "option": "Option construction, methods, `?`, unwrap_or",
    "result": "Result construction, `?`, unwrap",
    "optchain": "`?.field` / `?.method(..)` / `?[i]` with short-circuit",
    "guard": "guard let and guard cond",
    "with": "record update over a struct or exception value",
    "units": "unit literal erased to its base value",
    "control": "if / if let / match / loop / while / for-range / break / continue",
    "structs": "struct decl, literal, field access, impl methods",
    "enums": "unit and payload variants, match by tag",
    "print": "print / println! / print! / panic! / assert!",
    "defer": "defer and errdefer via try/finally",
    "catch": "raise + catch with one error type",
    "vectors": "Vec literals, len, push, pop, first, last, index",
    "closures": "no lowering (explicit hole)",
}


class PythonLane(Lane):
    """Emit a Python module from the shared IR."""

    name = "python"
    capabilities = CAPABILITIES

    def __init__(self) -> None:
        self.module: irl.Module | None = None
        self.fn: irl.IFn | None = None
        self.out = Emitter()
        self.temps = 0
        # Set while emitting a function body: whether it reached a `yield`.
        self.suspends = False
        self.defer_stmts: list[list[irl.Stmt]] = []
        self.fn_err_defers: list[irl.Stmt] = []
        self.loop_stack: list[dict[str, object]] = []
        self.struct_fields: dict[str, list[str]] = {}
        self.enum_variants: dict[str, list[str]] = {}
        # Mutability is a property of one binding, not of a name: a `let x`
        # inside a block used to poison every later `x = ..` in the function,
        # because the set it lived in had no scope. Each frame is one block.
        # name -> (mutable, emitted name). A shadowing `let` emits a new name
        # because Python assignment would clobber the outer binding, and the
        # reference language scopes it away.
        self.scopes: list[dict[str, tuple[bool, str, object]]] = [{}]
        self.shadow = 0
        self.shadow_slot_stack: list[dict[str, str]] = []

    # -- naming -----------------------------------------------------------

    def temp(self, hint: str = "t") -> str:
        self.temps += 1
        return f"_{hint}{self.temps}"

    # -- entry ------------------------------------------------------------

    def emit(self, module: irl.Module, *, source_name: str = "main.poly") -> str:
        self.module = module
        self.out = Emitter()
        self.temps = 0
        # Set while emitting a function body: whether it reached a `yield`.
        self.suspends = False
        self.units = unit_scales(module.items)
        self.struct_fields = {
            item.name: [name for name, _, _ in item.fields]
            for item in module.items
            if isinstance(item, (irl.IStruct, irl.IError))
        }
        self.enum_variants = {
            item.name: [variant[0] for variant in item.variants]
            for item in module.items
            if isinstance(item, irl.IEnum)
        }
        self.enum_unit_variants = {
            item.name: {variant[0] for variant in item.variants if variant[1] is None}
            for item in module.items
            if isinstance(item, irl.IEnum)
        }
        self.impl_methods: dict[str, list[irl.IFn]] = {}
        self._union_base_emitted = False
        for item in module.items:
            if not isinstance(item, irl.IImpl) or item.ty.ty is None:
                continue
            owner = item.ty.ty.name
            # A struct or an enum has a class body to hang methods on. Anything
            # else (a primitive, a slice) has none, and the reference backend
            # rejects the `impl` outright, so the lane refuses it too instead of
            # inventing a spelling the other lanes cannot match.
            if owner in self.struct_fields or owner in self.enum_variants:
                self.impl_methods.setdefault(owner, []).extend(item.methods)
        self.out.line(f'"""Lowered from {source_name} by the shared lowering layer."""')
        self.out.lines(Prelude.rstrip("\n").splitlines())
        self.out.blank()
        for item in module.items:
            self.item(item)
        self.entry(module)
        return self.out.text()

    def entry(self, module: irl.Module) -> None:
        functions = module.functions()
        has_main = any(fn.name == "main" for fn in functions)
        self.out.line('if __name__ == "__main__":')
        with self.out.indent():
            if has_main:
                self.out.line("_pl_main = main()")
                self.out.line("if _pl_main is not None:")
                with self.out.indent():
                    self.out.line("print(_pl_main)")
            else:
                self.out.line("pass")

    # -- items ------------------------------------------------------------

    def item(self, item: irl.Item) -> None:
        if isinstance(item, irl.IFn):
            self.function(item)
        elif isinstance(item, irl.IStruct):
            self.struct(item)
        elif isinstance(item, irl.IError):
            self.struct(item, kind="exception")
        elif isinstance(item, irl.IEnum):
            self.enum(item)
        elif isinstance(item, irl.IImpl):
            owner = item.ty.ty.name if item.ty.ty is not None else ""
            if owner in self.impl_methods:
                # Already emitted inside the class body of that owner.
                return
            raise self.refuse(
                item,
                f"`impl {item.ty.text or owner}` has no type to extend "
                f"(by design: the reference backend rejects this too)",
            )
        elif isinstance(item, irl.IConst):
            value = self.expr(item.value) if item.value is not None else "None"
            self.out.line(f"{item.name} = {value}")
            self.out.blank()
        elif isinstance(
            item,
            (
                irl.IUnit,
                irl.ITypeAlias,
                irl.IUse,
                irl.IImport,
                irl.IInclude,
                irl.ITrait,
            ),
        ):
            self.out.line(
                f"# {type(item).__name__} {getattr(item, 'name', '')} has no run-time form."
            )
        elif isinstance(item, irl.IMod):
            for sub in item.items or []:
                self.item(sub)
        elif isinstance(item, irl.IUnion):
            self.union(item)
        elif isinstance(item, irl.IUnsupported):
            raise self.refuse(item)

    def struct(self, item: irl.IStruct | irl.IError, kind: str = "struct") -> None:
        if getattr(item, "generics", []):
            raise self.refuse(item, "a generic struct needs monomorphisation first")
        names = [name for name, _, _ in item.fields]
        self.out.line(f"class {item.name}:")
        with self.out.indent():
            self.out.line(f'"""A lowered {kind}."""')
            self.out.line(
                "__slots__ = (" + ", ".join(repr(name) for name in names) + ")"
                if names
                else "pass"
            )
            if names:
                self.out.line("")
                self.out.line(f"def __init__(self, {', '.join(names)}):")
                with self.out.indent():
                    for name in names:
                        self.out.line(f"self.{name} = {name}")
                self.out.line("")
                self.out.line("def __repr__(self):")
                with self.out.indent():
                    body = ", ".join(f"{name}=%r" for name in names)
                    self.out.line(
                        f'return "{item.name}({body})" % ('
                        + ", ".join(f"self.{name}" for name in names)
                        + ",)"
                        if names
                        else ""
                    )
                self.out.line("")
                self.out.line("def __eq__(self, other):")
                with self.out.indent():
                    self.out.line(f"if not isinstance(other, {item.name}):")
                    with self.out.indent():
                        self.out.line("return NotImplemented")
                    self.out.line(
                        "return ("
                        + ", ".join(f"self.{name}" for name in names)
                        + ",) == ("
                        + ", ".join(f"other.{name}" for name in names)
                        + ",)"
                    )
            for method in self.impl_methods.get(item.name, []):
                self.out.line("")
                self.function(method, owner=item.name, in_class=True)
        self.out.blank()

    def _emit_union_base(self) -> None:
        lines = [
            "import struct as _pl_struct",
            "class _UnionBase:",
            '    """Byte storage for a C-style union (SPEC 8.23.14)."""',
            "    __slots__ = (\"_buf\",)",
            "    _KINDS = {}",
            "    _SIZE = 0",
            "    def __init__(self, **values):",
            "        object.__setattr__(self, \"_buf\", bytearray(type(self)._SIZE))",
            "        if len(values) != 1:",
            "            raise TypeError(f\"union {type(self).__name__} needs exactly one field, got {len(values)}\")",
            "        for name, value in values.items():",
            "            self._write(name, value)",
            "    def _write(self, name, value):",
            "        kind = type(self)._KINDS.get(name)",
            "        if kind is None:",
            "            raise TypeError(f\"union {type(self).__name__} has no field {name!r}\")",
            "        _width, code = _UNION_KINDS[kind]",
            "        if kind == \"bool\":",
            "            value = bool(value)",
            "        packed = _pl_struct.pack(\"<\" + code, value)",
            "        buf = object.__getattribute__(self, \"_buf\")",
            "        buf[0:len(packed)] = packed",
            "    def _read(self, name):",
            "        kind = type(self)._KINDS.get(name)",
            "        if kind is None:",
            "            raise TypeError(f\"union {type(self).__name__} has no field {name!r}\")",
            "        _width, code = _UNION_KINDS[kind]",
            "        buf = object.__getattribute__(self, \"_buf\")",
            "        return _pl_struct.unpack_from(\"<\" + code, buf, 0)[0]",
            "    def _copy(self):",
            "        clone = object.__new__(type(self))",
            "        object.__setattr__(clone, \"_buf\", bytearray(object.__getattribute__(self, \"_buf\")))",
            "        return clone",
        ]
        for line in lines:
            self.out.line(line)
        self.out.line("_UNION_KINDS = {")
        with self.out.indent():
            for k, v in [
                ("i8", (1, "b")), ("i16", (2, "h")), ("i32", (4, "i")), ("i64", (8, "q")),
                ("u8", (1, "B")), ("u16", (2, "H")), ("u32", (4, "I")), ("u64", (8, "Q")),
                ("usize", (8, "Q")), ("isize", (8, "q")),
                ("f32", (4, "f")), ("f64", (8, "d")),
                ("bool", (1, "?")), ("char", (4, "I")),
            ]:
                self.out.line(f'{k!r}: {v},')
        self.out.line("}")
        self.out.blank()

    def union(self, item: irl.IUnion) -> None:
        """Emit a buffer-backed class sharing one byte range, like the translator."""
        if not self._union_base_emitted:
            self._emit_union_base()
            self._union_base_emitted = True
        fields = [name for name, _, _ in item.fields]
        kinds: dict[str, str] = {}
        widths: list[int] = []
        _KIND_WIDTHS = {
            "i8": 1, "i16": 2, "i32": 4, "i64": 8,
            "u8": 1, "u16": 2, "u32": 4, "u64": 8,
            "usize": 8, "isize": 8,
            "f32": 4, "f64": 8,
            "bool": 1,
            "char": 4,
        }
        for name, ty_text, _pub in item.fields:
            kind = (ty_text.text or "").strip()
            # Normalise spelling: i8 stays i8; unannotated defaults to i64.
            if kind not in _KIND_WIDTHS:
                # Try the resolved Ty kind as a fallback (primitives store as i64).
                ty = getattr(ty_text, "ty", None)
                if ty is not None and getattr(ty, "kind", "") in _KIND_WIDTHS:
                    kind = ty.kind
                else:
                    kind = "i64"
            if kind not in _KIND_WIDTHS:
                raise self.refuse(
                    item,
                    f"field `{name}` is {kind or 'not a scalar'}; a union field must be an integer, float or bool",
                )
            kinds[name] = kind
            widths.append(_KIND_WIDTHS[kind])
        size = max(widths) if widths else 1
        self.out.line(f"class {item.name}(_UnionBase):")
        with self.out.indent():
            self.out.line('"""A lowered union."""')
            self.out.line("__slots__ = ()")
            self.out.line(
                "_KINDS = {"
                + ", ".join(f"{name!r}: {kind!r}" for name, kind in kinds.items())
                + "}"
            )
            self.out.line(f"_SIZE = {size}")
            for name in fields:
                self.out.line(
                    f"{name} = property("
                    f'lambda self: self._read({name!r}), '
                    f'lambda self, value: self._write({name!r}, value))'
                )
        self.out.blank()

    def enum(self, item: irl.IEnum) -> None:
        self.out.line(f"class {item.name}:")
        with self.out.indent():
            self.out.line('"""A lowered enum: a tag plus its payload slots."""')
            self.out.line("__slots__ = ('tag', 'payload')")
            self.out.line("")
            self.out.line("def __init__(self, tag, payload=()):")
            with self.out.indent():
                self.out.line("self.tag = tag")
                self.out.line("self.payload = payload")
            self.out.line("")
            self.out.line("def __repr__(self):")
            with self.out.indent():
                self.out.line("if not self.payload:")
                with self.out.indent():
                    self.out.line('return f"({self.tag},)"')
                self.out.line(
                    'return f"({self.tag}, " + ", ".join(repr(x) for x in self.payload) + ")"'
                )
            self.out.line("")
            self.out.line("def __eq__(self, other):")
            with self.out.indent():
                self.out.line(f"if not isinstance(other, {item.name}):")
                with self.out.indent():
                    self.out.line("return NotImplemented")
                self.out.line(
                    "return (self.tag, self.payload) == (other.tag, other.payload)"
                )
            for name, payload in item.variants:
                self.out.line("")
                self.out.line("@staticmethod")
                self.out.line(f"def {name}(*payload):")
                with self.out.indent():
                    self.out.line(f"return {item.name}({name!r}, payload)")
            for method in self.impl_methods.get(item.name, []):
                self.out.line("")
                self.function(method, owner=item.name, in_class=True)
        self.out.blank()

    def function(
        self, fn: irl.IFn, owner: str | None = None, in_class: bool = False
    ) -> None:
        if fn.body is None:
            raise self.refuse(fn, "a bodyless declaration is a foreign import")
        self.fn = fn
        self.defer_stmts = []
        # `errdefer` is function-scoped, the way the reference runs it: the
        # handler below emits these, and a marker inside a nested block is not
        # a second chance at cleanup -- `if flag { errdefer .. }` stays inert.
        self.fn_err_defers = [
            stmt for stmt in fn.body.stmts if isinstance(stmt, irl.SErrDefer)
        ]
        self.scopes = [
            {
                p.name: (p.mutable, p.name, getattr(p.ty, "text", None))
                for p in fn.params
            }
        ]
        self.shadow = 0
        self.shadow_slot_stack = []
        name = fn.name
        params = [param.name for param in fn.params]
        keyword = "async def" if getattr(fn, "is_async", False) else "def"
        if owner is not None and not in_class:
            name = f"_pl_m_{owner}_{fn.name}"
            self.out.line(f"{keyword} {name}({', '.join(params)}):")
        else:
            self.out.line(f"{keyword} {name}({', '.join(params)}):")
        self.suspends = False
        with self.out.indent():
            self.out.line("try:")
            with self.out.indent():
                if not fn.body.stmts and fn.body.tail is None:
                    # An empty body still needs a statement inside `try:`.
                    self.out.line("pass")
                # `return` of a value-returning function must be evaluated
                # before the function's `defer` bodies run (SPEC: compute the
                # return value first, then run defer).  Emitting it after
                # `block_stmts` put it outside the defer `try`/`finally`, so
                # defer mutated the binding before the return read it.  Passing
                # `tail=True, as_return=True` evaluates it inside the try.
                self._fn_ret_ty = fn.ret.ty if fn.ret is not None else None
                self.block_stmts(fn.body, tail=True, as_return=self.returns_a_value(fn))
                self._fn_ret_ty = None
                if fn.body.tail is not None and not self.returns_a_value(fn):
                    # A block's last expression without a `;` is its tail.
                    # In a unit function that tail still runs — a trailing
                    # `match` prints its arm — so emit it as a statement.  (For
                    # value-returning functions the tail is emitted as a
                    # `return` inside block_stmts above.)
                    self.stmt_expr(fn.body.tail)
                if self.is_generator(fn) and not self.suspends:
                    # Declared `Iterator<T>` but never suspends: CPython decides
                    # generator-ness from the compiled body, so `yield from
                    # empty()` would otherwise iterate a `None`. An unreachable
                    # `yield` is how the source says "complete immediately".
                    self.out.line("if False:")
                    with self.out.indent():
                        self.out.line("yield")
            self.out.line("except _pl_Propagate as _pl_p:")
            with self.out.indent():
                self.err_defers()
                self.out.line("if _pl_p.option:")
                with self.out.indent():
                    self.out.line("return _pl_NONE")
                self.out.line("return _pl_err(_pl_p.value)")
        self.out.blank()

    def is_generator(self, fn: irl.IFn) -> bool:
        """Whether the declaration names an iterator/generator return type."""
        ty = fn.ret.ty if fn.ret is not None else None
        if ty is None or not isinstance(ty.name, str):
            return False
        return ty.name.split("<", 1)[0] in {"Iterator", "Generator"}

    def returns_a_value(self, fn: irl.IFn) -> bool:
        ty = fn.ret.ty if fn.ret is not None else None
        return not (ty is None or ty.kind == "unit")

    # -- statements -------------------------------------------------------

    def block_stmts(self, block: irl.Block, *, tail: bool = True, as_return: bool = False) -> None:
        """Emit statements; `defer` bodies run at the end of this block.

        A block's last expression is evaluated for its effect when the block
        sits in statement position — `loop { f() }` calls `f`, and a trailing
        `match` prints its arm. A caller that wants the value instead reads
        ``block.tail`` itself and passes ``tail=False``; otherwise the tail
        would be emitted twice.
        """
        saved = list(self.defer_stmts)
        self.scopes.append({})
        self.defer_stmts.append([])
        defers = self.defer_stmts[-1]
        if block.stmts:
            self.defer_scan(block.stmts, defers)
        shadowed = self.shadowed_bindings(block)
        saved_shadow = [(name, self.shadow_name(name)) for name in shadowed]
        slot_map = {name: slot for name, slot in saved_shadow}
        self.shadow_slot_stack.append(slot_map)
        if shadowed:
            self.out.line("try:")
            with self.out.indent():
                self.block_body(block, tail=tail, defers=defers, as_return=as_return)
            self.out.line("finally:")
            with self.out.indent():
                for name, slot in reversed(saved_shadow):
                    self.out.line(f"{name} = {slot}")
        else:
            self.block_body(block, tail=tail, defers=defers, as_return=as_return)
        self.shadow_slot_stack.pop()
        self.scopes.pop()
        # Restore by assignment, not `pop()` then `extend(saved)`: the extend
        # re-added every frame this block inherited, so each nesting level
        # doubled the inherited defers -- which is how one block-bodied
        # `errdefer` ended up with two copies in the frame it lived in.
        self.defer_stmts[:] = saved

    def shadowed_bindings(self, block: irl.Block) -> list[str]:
        """Bindings this block introduces that another live scope already owns.

        `let x` inside a block shadows the outer `x` for that block only, but
        Python has one namespace per function: the emitted assignment would
        overwrite the outer value and the rest of the function would read the
        inner one. The caller saves those names around the block instead, so
        the outer binding is what survives it.
        """
        if len(self.scopes) == 1:
            return []
        seen: list[str] = []
        for stmt in block.stmts:
            if not isinstance(stmt, irl.SLet):
                continue
            pattern = stmt.pattern
            name = pattern.name if isinstance(pattern, irl.PIdent) else None
            if name is None or name in seen:
                continue
            if any(name in frame for frame in self.scopes[:-1]):
                seen.append(name)
        return seen

    def shadow_name(self, name: str) -> str:
        """A fresh slot that holds a shadowed binding's outer value."""
        self.shadow += 1
        return f"_pl_sh{self.shadow}_{name}"

    def block_body(
        self, block: irl.Block, *, tail: bool, defers: list[irl.Stmt], as_return: bool = False
    ) -> None:
        """Emit a block's statements and its defers, without its scope frame."""
        if defers:
            self.out.line("try:")
            with self.out.indent():
                self.block_suite(block, tail=tail, as_return=as_return)
            self.out.line("finally:")
            with self.out.indent():
                for stmt in reversed(defers):
                    self.defer_body(stmt)
            return
        self.block_suite(block, tail=tail, as_return=as_return)

    def block_suite(self, block: irl.Block, *, tail: bool, as_return: bool = False) -> None:
        """Emit a block's statements, with `pass` when there are none.

        Python refuses an empty suite, and an empty block is legal Polyglot:
        `loop { }`, `if x > 0 { }` and `for i in 0..0 { }` all lower to a header
        with nothing under it, which Python reads as an `IndentationError` at
        the next dedented line. A `defer`-only block is the same shape, because
        the marker is not a statement in the output.
        """
        mark = self.out.mark()
        for stmt in block.stmts:
            # Both markers are emitted by their owner -- `defer` by the
            # enclosing `try`/`finally`, `errdefer` by the error handler -- and
            # never in the suite, where they would also run on a clean exit.
            if not isinstance(stmt, (irl.SDefer, irl.SErrDefer)):
                self.stmt(stmt)
        if tail and block.tail is not None:
            if as_return:
                ret = getattr(self, "_fn_ret_ty", None)
                value = self.exit_wrapped(
                    self.wrap_to(ret, self.expr(block.tail))
                )
                self.out.line(f"return {value}")
            else:
                self.stmt_expr(block.tail)
        if self.out.since(mark) == 0:
            self.out.line("pass")

    def defer_scan(self, stmts, defers) -> None:
        for stmt in stmts:
            if isinstance(stmt, irl.SDefer):
                defers.append(stmt)

    def defer_body(self, stmt: irl.SDefer | irl.SErrDefer) -> None:
        """Emit the body of a `defer`/`errdefer`, never the marker itself."""
        body = stmt.body
        if isinstance(body, irl.Block):
            self.block_stmts(body)
        else:
            code = self.expr(body)
            self.out.line(code)

    def err_defers(self) -> None:
        """Emit the function's `errdefer` bodies, innermost declaration last.

        Only the ones written directly in the function body run: the reference
        answers nothing for an `errdefer` a nested block owns, because the block
        is gone by the time the function returns its Err.
        """
        for stmt in reversed(self.fn_err_defers):
            self.defer_body(stmt)

    def exit_wrapped(self, code: str) -> str:
        """Send a written-out `return` through the error-exit helper.

        A function with an `errdefer` has to notice a `return Err(..)`, not just
        a `?`: `_pl_exit_err` raises `_pl_Propagate` for an Err value so the
        handler runs the cleanup, and passes an Ok straight through. Functions
        with no `errdefer` keep the plain `return`, which is most of them.
        """
        if not self.fn_err_defers:
            return code
        return f"_pl_exit_err({code})"

    def stmt(self, stmt: irl.Stmt) -> None:
        if isinstance(stmt, irl.SLet):
            self.stmt_let(stmt)
        elif isinstance(stmt, irl.SExpr):
            self.stmt_expr(stmt.expr)
        elif isinstance(stmt, irl.SGuardBind):
            self.stmt_guard_bind(stmt)
        elif isinstance(stmt, irl.SGuardCheck):
            cond = self.expr(stmt.cond)
            self.out.line(f"if not ({cond}):")
            with self.out.indent():
                self.block_stmts(stmt.else_block)
        elif isinstance(stmt, (irl.SDefer, irl.SErrDefer)):
            self.defer_body(stmt)
        elif isinstance(stmt, irl.SCatch):
            self.stmt_catch(stmt)
        elif isinstance(stmt, irl.SItem):
            self.item(stmt.item)
        else:
            raise self.refuse(stmt)

    def resolve(self, name: str) -> str:
        """The Python name a source binding currently maps to."""
        for frame in reversed(self.scopes):
            if name in frame:
                return frame[name][1]
        return name

    def bind(self, name: str, mutable: bool, ty=None) -> str:
        """Record a binding in the innermost frame and return the name to emit.

        The name is not rewritten when it shadows another. A block-local `let`
        overwrites the outer binding in the emitted function, which is what the
        reference backend does too, so the two stay comparable; see NOTES.md for
        the divergence this leaves open.
        """
        self.scopes[-1][name] = (mutable, name, ty)
        return name

    def check_assignable(self, target: irl.Expr, node: irl.Expr) -> None:
        if not isinstance(target, irl.EVar):
            return
        for frame in reversed(self.scopes):
            if target.name in frame:
                mutable, _emitted, _ty = frame[target.name]
                if mutable:
                    return
                raise self.refuse(
                    node,
                    f"cannot assign to immutable binding `{target.name}`; "
                    f"name the binding `let mut {target.name}`",
                )

    def binding_type(self, name: str):
        for frame in reversed(self.scopes):
            if name in frame:
                return frame[name][2]
        return None

    def _is_usize_binding(self, name: str) -> bool:
        ty = self.binding_type(name)
        return ty == "usize"

    def stmt_let(self, stmt: irl.SLet) -> None:
        if stmt.bang:
            raise self.refuse(
                stmt, "`let!` needs a scope construct this lane has not lowered"
            )
        if stmt.value is None:
            raise self.refuse(stmt, "a binding without a value")
        declared = stmt.ty.ty if getattr(stmt, "ty", None) is not None else None
        code = self.wrap_to(declared, self.expr(stmt.value))
        if stmt.else_block is not None:
            cond, binds = self.pattern_bind(stmt.pattern, self.materialise(code))
            self.out.line(f"if not ({cond}):")
            with self.out.indent():
                self.block_stmts(stmt.else_block)
            self.out.lines(binds)
            return
        if isinstance(stmt.pattern, irl.PIdent):
            _ty = stmt.ty.text if getattr(stmt, "ty", None) is not None else None
            if (
                self.shadow_slot_stack
                and stmt.pattern.name in self.shadow_slot_stack[-1]
            ):
                _slot = self.shadow_slot_stack[-1].pop(stmt.pattern.name)
                self.out.line(f"{_slot} = {stmt.pattern.name}")
            name = self.bind(stmt.pattern.name, stmt.mutable, _ty)
            if _ty == "usize":
                self.out.line(
                    "if not (0 <= "
                    + code
                    + " < (1 << 64)): raise OverflowError("
                    + 'f"value {'
                    + code
                    + '} does not fit in usize (target width 64-bit)")'
                )
            self.out.line(f"{name} = {code}")
            return
        if isinstance(stmt.pattern, irl.PWild):
            return
        cond, binds = self.pattern_bind(stmt.pattern, self.materialise(code))
        if cond != "True":
            self.out.line(f"if not ({cond}):")
            with self.out.indent():
                self.out.line('raise RuntimeError("irrefutable pattern did not match")')
        self.out.lines(binds)

    def stmt_expr(self, expr: irl.Expr | None) -> None:
        if expr is None:
            return
        code = self.expr(expr)
        if self.is_temp(code):
            return
        self.out.line(code)

    def stmt_guard_bind(self, stmt: irl.SGuardBind) -> None:
        code = self.materialise(self.expr(stmt.value))
        cond, binds = self.pattern_bind(stmt.pattern, code, strict=True)
        self.out.line(f"if not ({cond}):")
        with self.out.indent():
            self.block_stmts(stmt.else_block)
        self.out.lines(binds)

    def stmt_catch(self, stmt: irl.SCatch) -> None:
        self.out.line("try:")
        with self.out.indent():
            self.block_stmts(stmt.body)
        self.out.line("except _pl_Raised as _pl_caught:")
        with self.out.indent():
            self.out.line(f"{stmt.name} = _pl_caught.value")
            ty = stmt.ty.text if stmt.ty is not None else ""
            if ty and ty != "()" and ty in self.struct_fields:
                self.out.line(f"if not isinstance({stmt.name}, {ty}):")
                with self.out.indent():
                    self.out.line("raise")
            self.block_stmts(stmt.handler)

    def is_temp(self, code: str) -> bool:
        return (
            code.startswith("_")
            and code[1:2].isalpha()
            and code.endswith(tuple("0123456789"))
        )

    @staticmethod
    def is_statement_code(code: str) -> bool:
        """True when rendered code is statements, not an expression.

        A labelled `break` renders as `_pl_brk1 = True; break`, which can only
        be a line of its own. A string literal may contain the same characters,
        so it is excluded rather than searched.
        """
        stripped = code.lstrip()
        if stripped.startswith(('"', "'")):
            return False
        return ";" in code or "\n" in code

    # -- patterns ---------------------------------------------------------

    def materialise(self, code: str) -> str:
        """Bind *code* to a temp: a pattern test may read it twice."""
        tmp = self.temp("v")
        self.out.line(f"{tmp} = {code}")
        return tmp

    def pattern_names(self, pattern: irl.Pat) -> list[str]:
        """Every name a pattern binds, in source order."""
        if isinstance(pattern, irl.PIdent):
            return [pattern.name]
        if isinstance(pattern, irl.PBind):
            return [pattern.name, *self.pattern_names(pattern.inner)]
        names: list[str] = []
        if isinstance(pattern, irl.PStruct):
            for _field, sub in pattern.fields:
                names.extend(self.pattern_names(sub))
            return names
        for attribute in ("elems", "args", "alts"):
            for sub in getattr(pattern, attribute, None) or []:
                names.extend(self.pattern_names(sub))
        return names

    def guard_bindings(self, names: list[str], emit) -> None:
        """Run *emit*, putting a shadowed outer binding back afterwards.

        A `match` arm or an `if let` binds a name for the length of the
        construct, not the function. Python has one namespace per function, so
        the value is saved around the construct and restored in a `finally`,
        which is also what `break`, `continue` and `return` take.
        """
        saved = [
            (name, self.shadow_name(name))
            for name in dict.fromkeys(names)
            if any(name in frame for frame in self.scopes)
        ]
        if not saved:
            emit()
            return
        for name, slot in saved:
            self.out.line(f"{slot} = {name}")
        self.out.line("try:")
        with self.out.indent():
            emit()
        self.out.line("finally:")
        with self.out.indent():
            for name, slot in reversed(saved):
                self.out.line(f"{name} = {slot}")

    def pattern_bind(
        self, pattern: irl.Pat, code: str, strict: bool = False
    ) -> tuple[str, list[str]]:
        """A Python condition for the pattern plus the bindings it introduces.

        *code* is wrapped in parentheses on every use: a rendered operand can be
        a conditional expression, and `A if C else B.some` is not `(A if C else B).some`.
        """
        code = f"({code})"
        if isinstance(pattern, irl.PWild):
            return "True", []
        if isinstance(pattern, irl.PRest):
            return "True", []
        if isinstance(pattern, irl.PIdent):
            return "True", [f"{pattern.name} = {code}"]
        if isinstance(pattern, irl.PBind):
            inner_cond, inner_binds = self.pattern_bind(pattern.inner, code, strict)
            return inner_cond, [f"{pattern.name} = {code}"] + inner_binds
        if isinstance(pattern, irl.PLit):
            value = self.expr(pattern.value)
            return f"{code} == {value}", []
        if isinstance(pattern, irl.POr):
            conditions = []
            binds: list[str] = []
            for alt in pattern.alts:
                cond, alt_binds = self.pattern_bind(alt, code, strict)
                conditions.append(f"({cond})")
                if alt_binds and not binds:
                    binds = alt_binds
            return " or ".join(conditions) or "True", binds
        if isinstance(pattern, irl.PTuple):
            binds = []
            for index, elem in enumerate(pattern.elems):
                _cond, elem_binds = self.pattern_bind(elem, f"{code}[{index}]", strict)
                binds.extend(elem_binds)
            return "True", binds
        if isinstance(pattern, irl.PSlice):
            binds = []
            for index, elem in enumerate(pattern.elems):
                _cond, elem_binds = self.pattern_bind(elem, f"{code}[{index}]", strict)
                binds.extend(elem_binds)
            return "True", binds
        if isinstance(pattern, irl.PEnum):
            leaf = pattern.path.split("::")[-1]
            if leaf == "Some":
                cond = f"{code}.some"
                binds: list[str] = []
                for index, arg in enumerate(pattern.args):
                    _c, arg_binds = self.pattern_bind(arg, f"{code}.value", strict)
                    binds.extend(arg_binds)
                return cond, binds
            if leaf == "None":
                return f"not {code}.some", []
            if leaf == "Ok":
                binds = []
                for arg in pattern.args:
                    _c, arg_binds = self.pattern_bind(arg, f"{code}.value", strict)
                    binds.extend(arg_binds)
                return f"{code}.is_ok()", binds
            if leaf == "Err":
                binds = []
                for arg in pattern.args:
                    _c, arg_binds = self.pattern_bind(arg, f"{code}.value", strict)
                    binds.extend(arg_binds)
                return f"not {code}.is_ok()", binds
            binds = []
            for index, arg in enumerate(pattern.args):
                _c, arg_binds = self.pattern_bind(
                    arg, f"{code}.payload[{index}]", strict
                )
                binds.extend(arg_binds)
            return f"{code}.tag == {leaf!r}", binds
        if isinstance(pattern, irl.PStruct):
            cls = pattern.path.split("::")[-1]
            binds = []
            for name, sub in pattern.fields:
                _c, sub_binds = self.pattern_bind(sub, f"{code}.{name}", strict)
                binds.extend(sub_binds)
            return f"isinstance({code}, {cls})", binds
        if isinstance(pattern, irl.PPath):
            leaf = pattern.path.split("::")[-1]
            if leaf == "None":
                return f"not {code}.some", []
            return f"{code}.tag == {leaf!r}", []
        if isinstance(pattern, irl.PRange):
            start = self.expr(pattern.start) if pattern.start is not None else "None"
            end = self.expr(pattern.end) if pattern.end is not None else "None"
            lower = f"{code} >= {start}" if pattern.start is not None else "True"
            upper = (
                (f"{code} <= {end}" if pattern.inclusive else f"{code} < {end}")
                if pattern.end is not None
                else "True"
            )
            return f"({lower}) and ({upper})", []
        raise self.refuse(pattern)

    # -- expressions ------------------------------------------------------

    def expr(self, expr: irl.Expr | None) -> str:
        if expr is None:
            return "None"
        kind = type(expr)
        if kind is irl.EInt:
            return str(expr.value)  # unit erased: `10_ms` is 10
        if kind is irl.EFloat:
            return repr(float(expr.value))
        if kind is irl.EStr:
            return py_string(expr.value)
        if kind is irl.EChar:
            return py_string(expr.value)
        if kind is irl.EBytes:
            return py_string(expr.value)
        if kind is irl.EBool:
            return "True" if expr.value else "False"
        if kind is irl.EVar:
            return self.resolve(expr.name)
        if kind is irl.ESome:
            return f"_pl_some({self.expr(expr.value)})"
        if kind is irl.ENone:
            return "_pl_NONE"
        if kind is irl.ECall:
            return self.expr_call(expr)
        if kind is irl.EMethod:
            return self.expr_method(expr)
        if kind is irl.EField:
            receiver_ty = expr.receiver.ty if expr.receiver is not None else None
            if receiver_ty is not None and receiver_ty.kind == "opt":
                raise self.refuse(
                    expr,
                    "`Option` member access needs `?` or `unwrap()` "
                    "(by design: the front end reports E003 for it)",
                )
            return f"{self.wrap(expr.receiver)}.{expr.name}"
        if kind is irl.EIndex:
            return f"{self.wrap(expr.receiver)}[{self.expr(expr.index)}]"
        if kind is irl.EOptChain:
            return self.expr_chain(expr)
        if kind is irl.EStructInit:
            args = ", ".join(
                f"{name}={self.expr(value)}" for name, value in expr.fields
            )
            if (
                expr.path in self.enum_variants
                or expr.path.split("::")[0] in self.enum_variants
            ):
                raise self.refuse(
                    expr, "enum construction is spelled `Enum::Variant(..)`"
                )
            return f"{expr.path}({args})"
        if kind is irl.EStructUpdate:
            tmp = self.temp("w")
            args = ", ".join(
                f"{name}={self.expr(value)}" for name, value in expr.fields
            )
            self.out.line(f"{tmp} = _pl_with({self.expr(expr.base)}, {args})")
            return tmp
        if kind is irl.ETuple:
            items = [self.expr(item) for item in expr.elems]
            return "(" + ", ".join(items) + ("," if len(items) == 1 else "") + ")"
        if kind is irl.EArray:
            return "[" + ", ".join(self.expr(item) for item in expr.elems) + "]"
        if kind is irl.ERepeat:
            return f"[{self.expr(expr.elem)}] * {self.expr(expr.count)}"
        if kind is irl.ERange:
            start = self.expr(expr.start) if expr.start is not None else "0"
            if expr.end is None:
                raise self.refuse(expr, "an open-ended range")
            end = self.expr(expr.end)
            return (
                f"range({start}, {end} + 1)"
                if expr.inclusive
                else f"range({start}, {end})"
            )
        if kind is irl.EUnary:
            operand = self.expr(expr.operand)
            if expr.op in {"&", "&mut", "*"}:
                return operand
            if expr.op == "!":
                return f"(not {operand})"
            return f"({expr.op}{operand})"
        if kind is irl.EBinary:
            return self.expr_binary(expr)
        if kind is irl.EAssign:
            self.check_assignable(expr.target, expr)
            # Only a name owns its width: the reference lane wraps what it
            # binds and what it assigns to a name, and leaves a field or an
            # element (`c.level = 300`, `v[0] = 300`) exactly as written.
            owned = expr.target.ty if isinstance(expr.target, irl.EVar) else None
            value_code = self.wrap_to(owned, self.expr(expr.value))
            target_code = self.expr(expr.target)
            if isinstance(expr.target, irl.EVar) and self._is_usize_binding(
                expr.target.name
            ):
                self.out.line(
                    "if not (0 <= "
                    + value_code
                    + " < (1 << 64)): raise OverflowError("
                    + 'f"value {'
                    + value_code
                    + '} does not fit in usize (target width 64-bit)")'
                )
            return f"{target_code} = {value_code}"
        if kind is irl.ECompoundAssign:
            self.check_assignable(expr.target, expr)
            op = expr.op.rstrip("=")
            target_code = self.expr(expr.target)
            value_code = self.expr(expr.value)
            owned = expr.target.ty if isinstance(expr.target, irl.EVar) else None
            result_code = self.wrap_to(owned, f"{target_code} {op} {value_code}")
            if isinstance(expr.target, irl.EVar) and self._is_usize_binding(
                expr.target.name
            ):
                self.out.line(
                    "if not (0 <= "
                    + result_code
                    + " < (1 << 64)): raise OverflowError("
                    + 'f"value {'
                    + result_code
                    + '} does not fit in usize (target width 64-bit)")'
                )
            return f"{target_code} = {result_code}"
        if kind is irl.EIf:
            return self.expr_if(expr)
        if kind is irl.EIfLet:
            return self.expr_iflet(expr)
        if kind is irl.EMatch:
            return self.expr_match(expr)
        if kind is irl.EBlock:
            tmp = self.temp("b")
            self.out.line(f"{tmp} = None")
            self.block_stmts(expr.body, tail=False)
            if expr.body.tail is not None:
                self.out.line(f"{tmp} = {self.expr(expr.body.tail)}")
            return tmp
        if kind is irl.ELoop:
            self.expr_loop(expr)
            return "None"
        if kind is irl.EWhile:
            self.expr_while(expr)
            return "None"
        if kind is irl.EWhileLet:
            self.expr_while_let(expr)
            return "None"
        if kind is irl.EFor:
            self.expr_for(expr)
            return "None"
        if kind is irl.EReturn:
            if expr.value is None:
                return "return"
            ret = self.fn.ret.ty if self.fn is not None and self.fn.ret else None
            value = self.exit_wrapped(self.wrap_to(ret, self.expr(expr.value)))
            return f"return {value}"
        if kind is irl.EBreak:
            return self.expr_break(expr)
        if kind is irl.EContinue:
            return self.expr_continue(expr)
        if kind is irl.EMacro:
            return self.expr_macro(expr)
        if kind is irl.ETryOp:
            call = "_pl_try_option" if self.try_is_option(expr) else "_pl_try_result"
            tmp = self.temp("q")
            self.out.line(f"{tmp} = {call}({self.expr(expr.expr)})")
            return tmp
        if kind is irl.EOk:
            return f"_pl_ok({self.expr(expr.value)})"
        if kind is irl.EErr:
            return f"_pl_err({self.expr(expr.value)})"
        if kind is irl.ECast:
            target_ty = expr.target.ty
            target = target_ty.kind if target_ty else "unknown"
            inner = self.expr(expr.expr)
            factor = cast_factor(
                self.units,
                self.unit_of(expr.expr),
                target_ty.unit if target_ty else None,
            )
            if target == "f64":
                scaled = f"float({inner})"
                return scaled if factor == 1.0 else f"({scaled} * {factor!r})"
            if target in {"i64", "bool"}:
                return f"int({inner})"
            if target == "str":
                return f"str({inner})"
            return inner
        if kind is irl.ERaise:
            tmp = self.temp("r")
            self.out.line(f"raise _pl_Raised({self.expr(expr.value)})")
            return tmp
        if kind is irl.EAwait:
            return f"await {self.expr(expr.expr)}"
        if kind is irl.EClosure:
            return self.expr_closure(expr)
        if kind is irl.EPath:
            name = "::".join(expr.segments)
            leaf = expr.segments[-1] if expr.segments else ""
            if leaf in {"None", "Some", "Ok", "Err"}:
                # A constructor used as a value: `Option::None` is not a Python
                # attribute, it is the absent Option.
                return {
                    "None": "_pl_NONE",
                    "Some": "_pl_some",
                    "Ok": "_pl_ok",
                    "Err": "_pl_err",
                }[leaf]
            if "::" in name:
                owner = name.split("::", 1)[0]
                if leaf in self.enum_unit_variants.get(owner, set()):
                    return f"{owner}.{leaf}()"
            return name.replace("::", ".")
        if kind is irl.EMethodRef:
            raise self.refuse(expr, "`&.name` method references")
        if kind is irl.EYield:
            # A Python `yield` suspends this very frame, which is what the
            # reference means by it, so the statement form needs no helper.
            self.suspends = True
            if expr.value is None:
                return "(yield)"
            return f"(yield {self.expr(expr.value)})"
        if kind is irl.EYieldFrom:
            # Delegation sits on Python's own `yield from`: CPython forwards
            # resume, send and close to the child and hands back its return
            # value, which is exactly the contract the frame plan describes.
            self.suspends = True
            return f"(yield from {self.expr(expr.value)})"
        if kind is irl.EUnsupported:
            raise self.refuse(
                expr, f"`{expr.node or 'construct'}` reached the lane unsupported"
            )
        raise self.refuse(expr, f"{kind.__name__} arrived with no branch")

    def expr_call(self, expr: irl.ECall) -> str:
        name = ""
        if isinstance(expr.callee, irl.EVar):
            name = expr.callee.name
        elif isinstance(expr.callee, irl.EPath):
            name = "::".join(expr.callee.segments)
        args = [self.expr(arg) for arg in expr.args]
        if name in {"print", "println"}:
            first = expr.args[0] if expr.args else None
            if isinstance(first, irl.EStr):
                text = first.value
                if _slot_count(text):
                    values = [self.expr(arg) for arg in expr.args[1:]]
                    call = f"_pl_fmt({py_string(text)}, {', '.join(values)})"
                    # `print` ends with a newline by default (SPEC 8.27.1), so
                    # both forms become one `print` of the formatted text.
                    return f"print({call})"
            rendered = ", ".join(args)
            return f"print({rendered})"
        if name == "Some":
            return f"_pl_some({args[0]})" if args else "_pl_NONE"
        if name == "None":
            return "_pl_NONE"
        if name in {"Option::None"}:
            return "_pl_NONE"
        if name in {"Option::Some"}:
            return f"_pl_some({args[0]})" if args else "_pl_NONE"
        if name in {"Result::Ok"}:
            return f"_pl_ok({args[0]})"
        if name in {"Result::Err"}:
            return f"_pl_err({args[0]})"
        if name in {"String::new", "Vec::new", "Vec::with_capacity"}:
            return '""' if name == "String::new" else "[]"
        if name == "String::from":
            return f"str({args[0]})"
        if name == "__chr":
            return f"_pl_chr({args[0]})"
        if name == "Box::new":
            return args[0]
        callee = self.expr(expr.callee)
        return f"{callee}({', '.join(args)})"

    def expr_method(self, expr: irl.EMethod) -> str:
        recv = self.wrap(expr.receiver)
        args = [self.expr(arg) for arg in expr.args]
        ty = expr.receiver.ty
        kind = ty.kind if isinstance(ty, Ty) else "unknown"
        if kind == "struct" and getattr(ty, "name", "") == "String":
            # `String` and `str` are the same Python str in this lane.
            kind = "str"
        name = expr.method
        iterator = kind == "unknown" or "Iterator" in str(getattr(ty, "name", ""))
        if isinstance(ty, Ty) and ty.is_numeric:
            if name == "abs" and not args:
                return f"abs({recv})"
            if name in {"min", "max"} and len(args) == 1:
                return f"{name}({recv}, {args[0]})"
            if name == "clamp" and len(args) == 2:
                return (
                    f"({args[0]} if {recv} < {args[0]} else "
                    f"({args[1]} if {recv} > {args[1]} else {recv}))"
                )
            if name == "round" and not args:
                return f"_pl_math.floor({recv} + 0.5)"
        if iterator and name in {"resume", "send"}:
            if name == "resume":
                return f"_pl_resume({recv})"
            return f"_pl_send({recv}, {args[0]})"
        if kind in {"opt", "result"} or kind == "unknown":
            if name in {"into_iter", "iter"} and kind in {"opt", "result"}:
                # An Option iterates zero or one value.
                if kind == "opt":
                    return f"([{recv}.value] if {recv}.some else [])"
                return f"([{recv}.value] if {recv}._ok else [])"
            if name == "unwrap_or_else":
                # The combinator calls the value, so the argument is already the
                # function to call: wrapping it in another lambda returns the
                # closure instead of its result.
                return f"{recv}.unwrap_or_else({args[0]})"
            if name in {
                "unwrap",
                "expect",
                "unwrap_or",
                "is_some",
                "is_none",
                "is_ok",
                "is_err",
                "ok",
                "ok_or",
                "clone",
                "map",
                "unwrap_err",
            }:
                if name == "map":
                    # `map` calls the value, so a closure argument is already
                    # the function: `lambda _pl_v: <closure>` would answer the
                    # closure itself and the payload would become a function.
                    return f"{recv}.map({args[0]})"
                if name == "unwrap_err":
                    return f"{recv}.value"
                if name in {"clone", "to_string", "to_owned"}:
                    return recv
                return f"{recv}.{name}({', '.join(args)})"
        if kind == "str":
            if name == "len":
                return f"len({recv})"
            if name == "to_upper" or name == "to_uppercase":
                return f"{recv}.upper()"
            if name == "to_lower" or name == "to_lowercase":
                return f"{recv}.lower()"
            if name == "trim":
                return f"{recv}.strip()"
            if name == "trim_start":
                return f"{recv}.lstrip()"
            if name == "trim_end":
                return f"{recv}.rstrip()"
            if name == "is_empty":
                return f"(not {recv})"
            if name == "is_ascii":
                return f"{recv}.isascii()"
            if name == "repeat":
                return f"({recv} * {args[0]})"
            if name in {"clone", "to_owned", "to_string"}:
                # `str` and `String` are the same Python `str`, so a conversion
                # to an owned string is the value itself.
                return recv
            if name == "contains":
                return f"({args[0]} in {recv})"
            if name == "starts_with":
                return f"{recv}.startswith({args[0]})"
            if name == "ends_with":
                return f"{recv}.endswith({args[0]})"
            if name == "chars":
                return f"list({recv})"
            if name == "split_whitespace":
                return f"{recv}.split()"
            if name == "find":
                return f"_pl_find({recv}, {args[0]})"
            if name == "rfind":
                return f"_pl_rfind({recv}, {args[0]})"
            if name == "lines":
                return f"_pl_lines({recv})"
            if name == "as_bytes":
                return f"list({recv}.encode())"
            if name == "split":
                return f"{recv}.split({args[0]})"
            if name == "replace":
                return f"{recv}.replace({args[0]}, {args[1]})"
            if name == "split_once":
                return f"_pl_split_once({recv}, {args[0]})"
            if name == "rsplit_once":
                return f"_pl_split_once({recv}, {args[0]}, True)"
            if name == "replacen":
                return f"{recv}.replace({args[0]}, {args[1]}, {args[2]})"
            if name == "trim_matches":
                return f"_pl_trim_matches({recv}, {args[0]})"
        if kind == "char":
            if name in {"to_uppercase", "to_upper"}:
                return f"{recv}.upper()"
            if name in {"to_lowercase", "to_lower"}:
                return f"{recv}.lower()"
            if name in {"to_string", "clone", "to_owned"}:
                return recv
        if kind in {"vec", "arr"} or iterator:
            if name == "join" and args:
                return f"{args[0]}.join({recv})"
            adapter = self._seq_adapter(name, recv, args)
            if adapter is not None:
                return adapter
        if kind in {"vec", "arr"}:
            if name == "len":
                return f"len({recv})"
            if name == "push":
                return f"{recv}.append({args[0]})"
            if name == "pop":
                tmp = self.temp("pop")
                self.out.line(f"{tmp} = {recv}.pop() if {recv} else None")
                # A ternary is an expression, not an atom: a chained `.unwrap_or(..)`
                # binds to `_pl_NONE` alone without the parentheses.
                return f"(_pl_some({tmp}) if {tmp} is not None else _pl_NONE)"
            if name in {"first", "last"}:
                tmp = self.temp("io")
                self.out.line(
                    f"{tmp} = {recv}[0] if {recv} else None"
                    if name == "first"
                    else f"{tmp} = {recv}[-1] if {recv} else None"
                )
                # A ternary is an expression, not an atom: a chained `.unwrap_or(..)`
                # binds to `_pl_NONE` alone without the parentheses.
                return f"(_pl_some({tmp}) if {tmp} is not None else _pl_NONE)"
            if name == "get":
                tmp = self.temp("get")
                idx = args[0]
                self.out.line(
                    f"{tmp} = {recv}[{idx}] if 0 <= {idx} < len({recv}) else None"
                )
                # A ternary is an expression, not an atom: a chained `.unwrap_or(..)`
                # binds to `_pl_NONE` alone without the parentheses.
                return f"(_pl_some({tmp}) if {tmp} is not None else _pl_NONE)"
            if name in {"iter", "into_iter"}:
                # A borrowed view and the container itself iterate the same
                # elements, and Python has no separate view to build.
                return recv
            if name in {"clone", "to_vec", "to_owned"}:
                # `to_vec` on a slice and `clone` on a Vec both mean "a copy":
                # `recv` alone would alias a mutable list.
                return f"list({recv})"
            if name == "is_empty":
                return f"(not {recv})"
            if name == "is_ascii":
                return f"{recv}.isascii()"
            if name == "sort":
                return f"{recv}.sort()"
            if name == "reverse":
                return f"{recv}.reverse()"
            if name == "contains":
                return f"({args[0]} in {recv})"
        if kind == "struct":
            return f"{recv}.{name}({', '.join(args)})"
        owner = ty.text if isinstance(ty, Ty) else ""
        if kind in {"opt", "result"} and name in {
            "to_string",
            "clone",
            "to_owned",
            "unwrap",
            "unwrap_or",
        }:
            # These are handled structurally below or are identity on the
            # payload; do not refuse just because the receiver's type tag is
            # missing (e.g. inside std:llm where a field is optional).
            if name in {"to_string", "clone", "to_owned"}:
                return recv
            if name == "unwrap":
                return f"{recv}.unwrap()"
            if name == "unwrap_or":
                return f"{recv}.unwrap_or({args[0] if args else 'None'})"
        if kind in {"opt", "result"}:
            raise self.refuse(
                expr,
                f"`{name}` on {owner or '?'} "
                "(by design: the front end reports E003 for it)",
            )
        if kind == "unknown" and name in {"to_string", "clone", "to_owned"}:
            return recv
        if kind == "unknown" and name == "len":
            return f"len({recv})"
        if kind == "unknown" and name == "contains":
            return f"({args[0]} in {recv})"
        if kind == "unknown":
            # The receiver never carried a type, so neither `check` nor this
            # lane can say whether the member exists. Naming that here keeps the
            # refusal out of the emitter backlog: the hole is in the shared type
            # pass, not in a missing branch below it.
            if name == "chars":
                return f"list({recv})"
            if name in {"to_string", "clone", "to_owned"}:
                return recv
            return f"{recv}.{name}({', '.join(args)})"
        if kind in {"unknown", "unit"}:
            if name == "chars":
                return f"list({recv})"
            if name in {"to_string", "clone", "to_owned"}:
                return recv
            return f"{recv}.{name}({', '.join(args)})"
        if name == "chars":
            return f"list({recv})"
        if name == "to_string":
            return recv
        if name == "clone":
            return recv
        return f"{recv}.{name}({', '.join(args)})"

    def _seq_adapter(self, name: str, recv: str, args: list[str]) -> str | None:
        """The iterator adapters and consumers, over a list.

        A Vec and the list this lane emits for it are the same object, and
        `iter()` already answers that list, so one table serves both a Vec
        receiver and the iterator built from one. The lazy adapters are
        comprehensions because Python has no separate view type here; `fold`
        and the predicates call into the prelude.
        """
        if name == "collect" and not args:
            # The adapters above already build lists, so collecting from one is
            # the list itself; `list(..)` is what copies a borrowed view.
            return f"list({recv})"
        if name == "sum" and not args:
            return f"sum({recv})"
        if name == "count" and not args:
            return f"len({recv})"
        if name == "fold" and len(args) == 2:
            return f"_pl_fold({args[1]}, {recv}, {args[0]})"
        if name == "filter" and len(args) == 1:
            return f"_pl_filter({args[0]}, {recv})"
        if name == "map" and len(args) == 1:
            return f"_pl_map({args[0]}, {recv})"
        if name == "flat_map" and len(args) == 1:
            return f"_pl_flat_map({args[0]}, {recv})"
        if name == "intersperse" and len(args) == 1:
            return f"_pl_intersperse({args[0]}, {recv})"
        if name == "skip" and len(args) == 1:
            # A negative count is zero, not `xs[-1:]`: Python's slice wraps
            # around, and the reference clamps at the bottom instead.
            return f"{recv}[max(0, {args[0]}):]"
        if name == "take" and len(args) == 1:
            return f"{recv}[:max(0, {args[0]})]"
        if name == "rev" and not args:
            return f"list(reversed({recv}))"
        if name == "chain" and len(args) == 1:
            return f"list({recv}) + list({args[0]})"
        if name == "zip" and len(args) == 1:
            return f"list(zip({recv}, {args[0]}))"
        if name == "enumerate" and not args:
            return f"list(enumerate({recv}))"
        if name == "any" and len(args) == 1:
            return f"any({args[0]}(item) for item in {recv})"
        if name == "all" and len(args) == 1:
            return f"all({args[0]}(item) for item in {recv})"
        return None

    def expr_closure(self, expr: irl.EClosure) -> str:
        """A closure, as a Python lambda when its body is one expression.

        Python lambdas close over the enclosing names by reference and this
        lane passes every owned value through unchanged, so a closure that only
        reads is indistinguishable from the reference lane's copy. A body that
        is an `if`, a `match` or a block with statements cannot be a lambda --
        Python lambdas hold one expression -- so it becomes a nested `def`
        built at the point the closure is, which closes over the same names the
        lambda would have.
        """
        names: list[str] = []
        for pattern, _ty in expr.params:
            if not isinstance(pattern, irl.PIdent):
                raise self.refuse(
                    expr, "a closure parameter pattern other than a plain name"
                )
            names.append(pattern.name)
        body = expr.body
        if isinstance(body, irl.EBlock):
            block = body.body
            if block.stmts:
                raise self.refuse(
                    expr,
                    "a closure body that runs a statement needs a named "
                    "function: write the body as `fn` and pass its name",
                )
            if block.tail is None:
                raise self.refuse(expr, "a closure body with no value")
            body = block.tail
        if isinstance(body, (irl.EIf, irl.EMatch, irl.ELoop)):
            return self._closure_def(names, body)
        params = ", ".join(names)
        mark = self.out.mark()
        text = self.expr(body)
        if self.out.since(mark):
            # Still one expression in the source, but not one in the output: a
            # `?.` chain answers through a temp, and that temp line would land
            # in the enclosing function reading a name only this closure binds.
            self.out.rollback(mark)
            return self._closure_def(names, body)
        return f"(lambda {params}: {text})"

    def _closure_def(self, names: list[str], body: irl.Expr) -> str:
        """Emit a closure body that needs statements as a nested function.

        An `if` or a `match` body cannot be a lambda -- Python lambdas hold one
        expression -- and `self.expr` would emit its `if` into the enclosing
        function, leaving the lambda to read a temp nobody reassigns. A nested
        `def` puts those statements inside the closure, where the reference
        backend puts them too, and closes over the same names.
        """
        name = self.temp("fn")
        params = ", ".join(names)
        self.out.line(f"def {name}({params}):")
        with self.out.indent():
            self.out.line(f"return {self.expr(body)}")
        return name

    def expr_chain(self, expr: irl.EOptChain) -> str:
        base = self.expr(expr.base)
        steps: list[str] = []
        for step, payload in expr.steps:
            if step == "field":
                steps.append(f"('field', {payload!r})")
            elif step == "index":
                steps.append(f"('index', {self.expr(payload)})")
            else:
                name, args = payload
                rendered = ", ".join(self.expr(arg) for arg in args)
                steps.append(f"('call', ({name!r}, [{rendered}]))")
        tmp = self.temp("c")
        self.out.line(f"{tmp} = _pl_chain({base}, [{', '.join(steps)}])")
        return tmp

    def expr_binary(self, expr: irl.EBinary) -> str:
        code = self.binary_code(expr)
        return self.wrapped(expr, code)

    def wrapped(self, expr: irl.Expr, code: str) -> str:
        """Apply the wrap a narrow integer result needs, if it needs one."""
        return self.wrap_to(expr.ty, code)

    def wrap_to(self, ty: Ty | None, code: str) -> str:
        """Reduce a value to the width `ty` declares, if it declares one.

        A narrow type owns its value on every path in: the binding, an
        assignment, and a `return`. The reference lane does the same, so
        `let a: i8 = 200` answers -56 here too.
        """
        if ty is None or not ty.wraps:
            return code
        sane = "True" if ty.signed else "False"
        return f"_pl_wrap({code}, {ty.bits}, {sane})"

    def binary_code(self, expr: irl.EBinary) -> str:
        left = self.expr(expr.left)
        right = self.expr(expr.right)
        op = expr.op
        if op == "&&":
            return f"({left} and {right})"
        if op == "||":
            return f"({left} or {right})"
        if op in {"/", "%"}:
            # Integer division and remainder follow Rust, not Python: the
            # reference lowers these through _div/_mod for the same reason.
            operand = expr.left.ty
            kind = operand.kind if operand is not None else None
            if op == "/" and operand is not None and operand.kind == "f64":
                return f"_pl_fdiv({left}, {right})"
            if kind in INTEGER_KINDS or kind is None:
                helper = "_pl_div" if op == "/" else "_pl_mod"
                return f"{helper}({left}, {right})"
            # Unknown (non-integer, non-f64) operand: keep Rust semantics by
            # routing through the runtime helper, which decides on the value.
            helper = "_pl_div" if op == "/" else "_pl_mod"
            return f"{helper}({left}, {right})"
        return f"({left} {op} {right})"

    def condition_code(self, expr: irl.Expr, keyword: str) -> str:
        """Render a condition, refusing a shape that has no truth value.

        The front end rejects these with `E003` (an `if` without `else` answers
        `()`), so a lane that reaches one holds a program the language already
        refused. Refusing here rather than emitting `if None:` keeps the lane
        from answering something the reference never would.
        """
        ty = expr.ty
        if ty is not None and ty.kind == "unit":
            raise self.refuse(expr, f"`{keyword}` condition must be bool, found ()")
        return self.expr(expr)

    def expr_if(self, expr: irl.EIf) -> str:
        tmp = self.temp("i")
        self.out.line(f"{tmp} = None")
        cond = self.condition_code(expr.cond, "if")
        self.out.line(f"if {cond}:")
        with self.out.indent():
            self.branch_value(expr.then, tmp)
        if expr.els is not None:
            self.out.line("else:")
            with self.out.indent():
                self.branch_value(expr.els, tmp)
        return tmp

    def expr_iflet(self, expr: irl.EIfLet) -> str:
        tmp = self.temp("il")
        self.out.line(f"{tmp} = None")
        code = self.materialise(self.expr(expr.value))
        cond, binds = self.pattern_bind(expr.pattern, code)

        def emit() -> None:
            self.out.line(f"if {cond}:")
            with self.out.indent():
                self.out.lines(binds)
                self.branch_value(expr.then, tmp)
            if expr.els is not None:
                self.out.line("else:")
                with self.out.indent():
                    self.branch_value(expr.els, tmp)

        self.guard_bindings(self.pattern_names(expr.pattern), emit)
        return tmp

    def branch_value(self, branch: irl.Block | irl.Expr | None, tmp: str) -> None:
        if branch is None:
            return
        if isinstance(branch, irl.Block):
            self.block_stmts(branch, tail=False)
            if branch.tail is not None:
                self.branch_value(branch.tail, tmp)
            return
        if isinstance(branch, (irl.EBreak, irl.EContinue, irl.EReturn, irl.ERaise)):
            # The arm leaves the control flow instead of producing a value.
            # `_mv = break` is not Python, and neither is assigning a labelled
            # `brk = True; break`, so the statement stands on its own.
            self.stmt_expr(branch)
            return
        code = self.expr(branch)
        if not code or code == "None":
            # A statement-shaped or unit-valued arm produces nothing to store.
            return
        if self.is_statement_code(code):
            self.out.line(code)
            return
        # A branch that produced a value through its own temp (`_i7`, `_mv3`,
        # `_b12`) still has to be copied into *this* branch's temp: the inner
        # temp belongs to the inner node, and the arm's value is what the
        # enclosing match, if or block reads afterwards. Dropping the copy is
        # how `match x { 0 => { 10 }, _ => { 20 } }` used to answer `None`.
        self.out.line(f"{tmp} = {code}")

    def expr_match(self, expr: irl.EMatch) -> str:
        scrutinee = self.expr(expr.scrutinee)
        target = self.temp("m")
        self.out.line(f"{target} = {scrutinee}")
        tmp = self.temp("mv")
        self.out.line(f"{tmp} = None")
        bound: list[str] = []

        def emit() -> None:
            first = True
            for arm in expr.arms:
                cond, binds = self.pattern_bind(arm.pattern, target)
                if arm.guard is not None:
                    guard = self.expr(arm.guard)
                    # The guard can read a name the pattern binds, and an
                    # `elif` chain has no block to run the binds in, so they
                    # join the condition as assignment expressions.
                    parts: list[str] = [] if cond == "True" else [cond]
                    for bind in binds:
                        name, _, value = bind.partition(" = ")
                        parts.append(f"(({name} := {value}) or True)")
                    binds = []
                    parts.append(guard)
                    cond = " and ".join(parts)
                keyword = "if" if first else "elif"
                first = False
                self.out.line(f"{keyword} {cond}:")
                with self.out.indent():
                    self.out.lines(binds)
                    self.branch_value(arm.body, tmp)
            self.out.line("else:")
            with self.out.indent():
                self.out.line("pass")

        for arm in expr.arms:
            bound.extend(self.pattern_names(arm.pattern))
        self.guard_bindings(bound, emit)
        return tmp

    def expr_loop(self, expr: irl.ELoop) -> None:
        flags = self.loop_flags(expr.label)
        if flags is not None:
            self.out.line(f"{flags['brk']} = False")
        self.loop_stack.append(flags or {"brk": None, "cont": None, "label": None})
        self.out.line("while True:")
        with self.out.indent():
            if flags is not None:
                self.out.line(f"if {flags['brk']}:")
                with self.out.indent():
                    self.out.line("break")
            self.block_stmts(expr.body)
            self.loop_footer(flags)
        self.loop_stack.pop()

    def loop_flags(self, label: str | None) -> dict[str, str] | None:
        if label is None:
            return None
        self.temps += 1
        return {
            "brk": f"_pl_brk{self.temps}",
            "cont": f"_pl_cnt{self.temps}",
            "label": label,
        }

    def loop_footer(self, flags: dict[str, str] | None) -> None:
        if flags is None:
            return
        self.out.line(f"if {flags['cont']}:")
        with self.out.indent():
            self.out.line(f"{flags['cont']} = False")
            self.out.line("continue")

    def expr_while(self, expr: irl.EWhile) -> None:
        flags = self.loop_flags(expr.label)
        if flags is not None:
            self.out.line(f"{flags['brk']} = False")
        cond = self.condition_code(expr.cond, "while")
        self.loop_stack.append(flags or {"brk": None, "cont": None, "label": None})
        header = f"if not {flags['brk']}: break" if flags is not None else None
        self.out.line(f"while {cond}:")
        with self.out.indent():
            if flags is not None:
                self.out.line(f"if {flags['brk']}:")
                with self.out.indent():
                    self.out.line("break")
            self.block_stmts(expr.body)
            self.loop_footer(flags)
        self.loop_stack.pop()
        del header

    def expr_while_let(self, expr: irl.EWhileLet) -> None:
        flags = self.loop_flags(expr.label)
        if flags is not None:
            self.out.line(f"{flags['brk']} = False")
        self.loop_stack.append(flags or {"brk": None, "cont": None, "label": None})

        def emit() -> None:
            self.out.line("while True:")
            with self.out.indent():
                if flags is not None:
                    self.out.line(f"if {flags['brk']}:")
                    with self.out.indent():
                        self.out.line("break")
                # Read the value inside the loop: it is the loop's condition,
                # and whatever it materialises runs once per iteration.
                code = self.materialise(self.expr(expr.value))
                cond, binds = self.pattern_bind(expr.pattern, code)
                extra = self.expr(expr.guard) if expr.guard is not None else None
                self.out.line(f"if not ({cond}):")
                with self.out.indent():
                    self.out.line("break")
                # The guard may read a name the pattern binds, so the binds
                # come first: `while let Some(v) = it.next() if v > 0` reads
                # `v` in the guard, not only in the body.
                self.out.lines(binds)
                if extra is not None:
                    self.out.line(f"if not ({extra}):")
                    with self.out.indent():
                        self.out.line("break")
                self.block_stmts(expr.body)
                self.loop_footer(flags)

        self.guard_bindings(self.pattern_names(expr.pattern), emit)
        self.loop_stack.pop()

    def expr_for(self, expr: irl.EFor) -> None:
        flags = self.loop_flags(expr.label)
        if flags is not None:
            self.out.line(f"{flags['brk']} = False")
        iterable = f"_pl_iter({self.expr(expr.iter)})"
        target: str
        if isinstance(expr.pattern, irl.PIdent):
            target = expr.pattern.name
        elif isinstance(expr.pattern, irl.PWild):
            target = "_"
        else:
            raise self.refuse(expr.pattern, "a refutable for-pattern")
        self.loop_stack.append(flags or {"brk": None, "cont": None, "label": None})

        def emit() -> None:
            self.out.line(f"for {target} in {iterable}:")
            with self.out.indent():
                if flags is not None:
                    self.out.line(f"if {flags['brk']}:")
                    with self.out.indent():
                        self.out.line("break")
                self.block_stmts(expr.body)
                self.loop_footer(flags)

        self.guard_bindings(self.pattern_names(expr.pattern), emit)
        self.loop_stack.pop()

    def expr_break(self, expr: irl.EBreak) -> str:
        if expr.label is not None:
            for frame in reversed(self.loop_stack):
                if frame.get("label") == expr.label:
                    return f"{frame['brk']} = True; break"
            raise self.refuse(expr, f"no enclosing loop labelled {expr.label!r}")
        if expr.value is not None:
            raise self.refuse(expr, "a break carrying a value")
        return "break"

    def expr_continue(self, expr: irl.EContinue) -> str:
        if expr.label is not None:
            frames = self.loop_stack
            if frames and frames[-1].get("label") == expr.label:
                return "continue"
            for frame in reversed(frames):
                if frame.get("label") == expr.label:
                    return f"{frame['cont']} = True; break"
            raise self.refuse(expr, f"no enclosing loop labelled {expr.label!r}")
        return "continue"

    def expr_macro(self, expr: irl.EMacro) -> str:
        name = expr.path.rstrip("!")
        if name in {"println", "print"}:
            args = expr.args
            if not args and expr.raw is None:
                return "print()" if name == "println" else "print(end='')"
            first = args[0] if args else None
            if isinstance(first, irl.EStr) and len(args) >= 1:
                text = first.value
                count = _slot_count(text)
                # Arguments past the last slot are still evaluated, in order,
                # before the macro prints: a call there may print too.
                for extra in args[1 + count :]:
                    code = self.expr(extra)
                    if not self.is_temp(code):
                        self.out.line(f"_pl_unused = {code}")
                rendered = [self.expr(arg) for arg in args[1:]]
                rest = ", ".join(rendered)
                if count == 0:
                    text = py_string(first.value)
                    return (
                        f"print({text})"
                        if name == "println"
                        else f"print({text}, end='')"
                    )
                call = f"_pl_fmt({py_string(text)}, {rest})"
                return (
                    f"print({call})" if name == "println" else f"print({call}, end='')"
                )
            rendered = ", ".join(self.expr(arg) for arg in args)
            return (
                f"print({rendered})"
                if name == "println"
                else f"print({rendered}, end='')"
            )
        if name == "panic":
            args = expr.args
            message = self.expr(args[0]) if args else py_string("panic")
            return f"raise RuntimeError({message})"
        if name == "assert":
            args = expr.args
            condition = self.expr(args[0]) if args else "False"
            message = (
                self.expr(args[1]) if len(args) > 1 else py_string("assertion failed")
            )
            return f"_pl_assert({condition}, {message})"
        if name == "format":
            args = expr.args
            if not args and expr.raw is None:
                return py_string("")
            first = args[0] if args else None
            if isinstance(first, irl.EStr) and len(args) >= 1:
                text = first.value
                count = _slot_count(text)
                for extra in args[1 + count :]:
                    code = self.expr(extra)
                    if not self.is_temp(code):
                        self.out.line(f"_pl_unused = {code}")
                rendered = [self.expr(arg) for arg in args[1:]]
                rest = ", ".join(rendered)
                if count == 0:
                    return py_string(first.value)
                return f"_pl_fmt({py_string(text)}, {rest})"
            if args:
                return self.expr(args[0])
            return py_string("")
        if name == "stringify":
            text = expr.raw or ""
            return py_string(text)
        if name == "join":
            rendered = ", ".join(self.expr(arg) for arg in expr.args)
            return f"_pl_join({rendered})"
        if name == "select":
            return self._emit_select(expr)
        raise self.refuse(expr, f"the `{expr.path}` macro has no lowering")

    def _split_top_level(self, text: str, sep: str) -> list[str]:
        """Split *text* on *sep* at paren/brace depth zero."""
        parts: list[str] = []
        current: list[str] = []
        depth = 0
        i = 0
        n = len(text)
        while i < n:
            char = text[i]
            if char in "({[":
                depth += 1
                current.append(char)
            elif char in ")}]":
                depth = max(0, depth - 1)
                current.append(char)
            elif depth == 0 and text.startswith(sep, i):
                parts.append("".join(current))
                current = []
                i += len(sep)
                continue
            else:
                current.append(char)
            i += 1
        if current:
            parts.append("".join(current))
        return [p.strip() for p in parts if p.strip()]

    def _fragment_ir(self, text: str):
        """Lower a Polyglot expression fragment to a shared IR node."""
        from compiler.core.lexer import Lexer
        from compiler.core.parser import Parser
        from compiler.lowering import ir as irl
        from compiler.lowering import lower as _lower
        from compiler.lowering import types as _types

        tokens = Lexer(text).lex()
        parser = Parser(tokens)
        ast_expr = parser.parse_expr()
        node = _lower._expr(ast_expr)
        # Type-annotate using a synthetic module so method dispatch and casts
        # see the real function/value types where possible.  The fragment is
        # wrapped in a function so the annotator has a valid container; its
        # parameters are empty, so free names stay unknown but still emit.
        import copy
        module = copy.copy(self.module)
        # shallow copy items list
        module.items = list(self.module.items)
        synth = irl.IFn(
            name="__select_frag",
            params=[],
            ret=None,
            body=irl.Block(stmts=[], tail=node),
            loc=node.loc,
        )
        module.items = module.items + [synth]
        _types.annotate(module)
        # extract the annotated tail from the synthetic function
        synth_fn = module.items[-1]
        return synth_fn.body.tail

    def _emit_select(self, expr: irl.EMacro) -> str:
        raw = expr.raw if isinstance(expr.raw, str) else ""
        if raw is None:
            raw = ""
        arms_text = self._split_top_level(raw, ",")
        arm_strs: list[str] = []
        for arm in arms_text:
            halves = self._split_top_level(arm, "=>")
            if len(halves) != 2:
                raise self.refuse(expr, f"`select!` arm `{arm}` has no `=>` handler")
            binding_parts = self._split_top_level(halves[0], "=")
            if len(binding_parts) != 2:
                raise self.refuse(
                    expr, f"`select!` arm `{arm}` must bind a name: `name = future => ...`"
                )
            name = binding_parts[0].strip()
            if not name.isidentifier():
                raise self.refuse(
                    expr, f"`select!` arm `{arm}` must bind an identifier"
                )
            future_text = binding_parts[1].strip()
            handler_text = halves[1].strip()
            future_ir = self._fragment_ir(future_text)
            handler_ir = self._fragment_ir(handler_text)
            future_py = self.expr(future_ir)
            handler_py = self.expr(handler_ir)
            arm_strs.append(
                f"({future_py}, lambda {name}: {handler_py})"
            )
        if not arm_strs:
            raise self.refuse(expr, "`select!` needs at least one arm")
        return f"await _pl_select([{', '.join(arm_strs)}])"

    def try_is_option(self, expr: irl.ETryOp) -> bool:
        ty = expr.expr.ty if expr.expr is not None else None
        return isinstance(ty, Ty) and ty.kind == "opt"

    def wrap(self, expr: irl.Expr | None) -> str:
        code = self.expr(expr)
        if isinstance(expr, (irl.EBinary, irl.EUnary, irl.EIf, irl.EMatch, irl.EBlock)):
            return f"({code})"
        return code
