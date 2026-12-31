"""The Zig lane: shared IR -> one Zig translation unit.

The same IR that the Python and C lanes read; only the spelling is Zig's.  Two
things make this lane cheaper than the C one: `?T` already *is* an Option, so
`?.` becomes an `if`-capture, and Zig generics let one `_Vec(T)` / `_Res(T)`
cover every payload type instead of a struct per instantiation.

Printing writes to a file descriptor rather than through libc's `stdout` /
`stderr` FILE* globals or `std.debug.print`, on purpose: `std.debug.print`
writes to stderr, and the FILE* globals are named `__stdoutp` / `__stderrp` on
macOS and `stdout` / `stderr` on glibc, so naming them by hand links on one
platform only. `write(2)` is the same call on both, and one buffer per `print`
is what the shared contract asks for on every lane.
"""

from __future__ import annotations

from compiler.lowering import ir as irl
from compiler.lowering.codegen.base import (
    Emitter,
    Lane,
    cast_factor,
    split_format_fields,
    unit_scales,
)
from compiler.lowering.types import Ty

CAPABILITIES = {
    "functions": "scalars, str, structs, Option and Result returns; recursion",
    "scalars": "i64 / bool / f64 / char / str literals and operators",
    "option": "`?T` for Option, `orelse` / `.?` for unwrap, `null` for None",
    "optchain": "`?.field` and `?.method(..)` as `if`-captures, short-circuit",
    "guard": "guard let as `orelse` with a noreturn else block, guard cond as `if`",
    "with": "record update as a struct literal that copies the untouched fields",
    "units": "unit literal erased to its base value",
    "control": "if / match / loop / while / for-range / break / continue / return",
    "structs": "struct decl, struct literal, field access, impl methods",
    "enums": "tagged union and `switch` with payload captures",
    "vectors": "_Vec(T) over i64/f64/bool/char/str, push/pop/first/last/get/len",
    "results": "_Res(T) with unwrap/unwrap_or/is_ok/is_err and `?`",
    "print": "print / println! through libc fwrite",
    "defer": "Zig's own `defer`, at the block boundary this lane emits",
    "catch": "no lowering (explicit hole)",
    "closures": "no lowering (explicit hole)",
}

_SLEEP_HELPER = """extern fn usleep(usec: u32) c_int;

fn _pl_sleep_ms(ms: i64) void {
    if (ms < 0) return;
    _ = usleep(@intCast(ms * 1000));
}

"""

_TASK_HELPER = """fn _PlTask(comptime T: type) type {
    return struct {
        value: T = undefined,
        done: bool = false,
        ctx: *anyopaque,
        run: *const fn (*anyopaque, *T) void,
        fn join(task: *@This()) T {
            if (!task.done) {
                task.run(task.ctx, &task.value);
                task.done = true;
                task.ctx = undefined;
            }
            return task.value;
        }
    };
}

fn _pl_task_join(comptime T: type, task: *_PlTask(T)) T {
    return task.join();
}

const _PlPendingTask = struct {
    task: *anyopaque,
    join: *const fn (*anyopaque) void,
};
var _pl_pending_tasks: [256]_PlPendingTask = undefined;
var _pl_pending_count: usize = 0;

fn _pl_pending_add(task: *anyopaque, join: *const fn (*anyopaque) void) void {
    if (_pl_pending_count >= _pl_pending_tasks.len) return;
    _pl_pending_tasks[_pl_pending_count] = .{ .task = task, .join = join };
    _pl_pending_count += 1;
}

fn _pl_drain() void {
    var index: usize = 0;
    while (index < _pl_pending_count) : (index += 1) {
        _pl_pending_tasks[index].join(_pl_pending_tasks[index].task);
    }
    _pl_pending_count = 0;
}

"""

_PRELUDE = """const std = @import("std");

// `write(2)` by hand, not `std.c.write`: the libc declaration is the same
// symbol on glibc and on darwin, and it needs no `@cImport` in a file that has
// no headers.
extern fn write(fd: i32, ptr: [*]const u8, count: usize) isize;

/// One `write` can be short (a signal, a pipe buffer). Loop until the text is
/// gone, so a long line on a pipe is not silently cut.
fn _pl_write_fd(fd: i32, text: []const u8) void {
    var sent: usize = 0;
    while (sent < text.len) {
        const wrote = write(fd, text.ptr + sent, text.len - sent);
        if (wrote <= 0) return;
        sent += @intCast(wrote);
    }
}

/// Every `print` in a lowered program goes through this: one buffer, one write,
/// stdout like every other lane.
fn _pl_write(comptime format: []const u8, args: anytype) void {
    var buffer: [4096]u8 = undefined;
    const text = std.fmt.bufPrint(&buffer, format, args) catch unreachable;
    _pl_write_fd(1, text);
}

/// Diagnostics go to stderr, the way the reference prints them: a refusal must
/// not look like program output on a pipe.
fn _pl_write_err(comptime format: []const u8, args: anytype) void {
    var buffer: [4096]u8 = undefined;
    const text = std.fmt.bufPrint(&buffer, format, args) catch unreachable;
    _pl_write_fd(2, text);
}

/// A narrow integer wraps at its declared width.  This lane keeps every
/// integer in `i64` — that is what the ABI passes — so a result that the
/// source declared `i8`/`u8`/… is truncated back to that width here.  Without
/// it `let a: i8 = 127; a + 1` answers 128 where C answers -128.
fn _pl_wrap_i8(value: i64) i64 {
    return @as(i64, @as(i8, @bitCast(@as(u8, @truncate(@as(u64, @bitCast(value)))))));
}

fn _pl_wrap_u8(value: i64) i64 {
    return @as(i64, @as(u8, @truncate(@as(u64, @bitCast(value)))));
}

fn _pl_wrap_i16(value: i64) i64 {
    return @as(i64, @as(i16, @bitCast(@as(u16, @truncate(@as(u64, @bitCast(value)))))));
}

fn _pl_wrap_u16(value: i64) i64 {
    return @as(i64, @as(u16, @truncate(@as(u64, @bitCast(value)))));
}

fn _pl_wrap_i32(value: i64) i64 {
    return @as(i64, @as(i32, @bitCast(@as(u32, @truncate(@as(u64, @bitCast(value)))))));
}

fn _pl_wrap_u32(value: i64) i64 {
    return @as(i64, @as(u32, @truncate(@as(u64, @bitCast(value)))));
}

/// `expr as usize` is the one cast the reference range-checks: a negative
/// value is refused at run time instead of wrapping, so this lane refuses it
/// with the same sentence and the same exit status rather than casting.
fn _pl_cast_usize(value: i64) i64 {
    if (value < 0) {
        _pl_write_err(
            "error: value {d} does not fit in usize (target width 64-bit)\\n",
            .{value},
        );
        std.process.exit(1);
    }
    return value;
}

/// `int("42")` is a parse, not a cast: the reference calls Python's `int()`,
/// which skips surrounding space, needs at least one digit, refuses anything
/// after it, and rejects a number wider than i64. `float()` is the same shape
/// with Python's own sentence when the text is not a number.
fn _pl_trim(text: []const u8) []const u8 {
    const blanks = " \\t\\r\\n";
    var start: usize = 0;
    var end: usize = text.len;
    while (start < end and std.mem.indexOfScalar(u8, blanks, text[start]) != null) {
        start += 1;
    }
    while (end > start and std.mem.indexOfScalar(u8, blanks, text[end - 1]) != null) {
        end -= 1;
    }
    return text[start..end];
}

fn _pl_int_of_str(text: []const u8) i64 {
    return std.fmt.parseInt(i64, _pl_trim(text), 10) catch {
        _pl_write_err("error: invalid literal for int() with base 10: '{s}'\\n", .{text});
        std.process.exit(1);
    };
}

fn _pl_float_of_str(text: []const u8) f64 {
    return std.fmt.parseFloat(f64, _pl_trim(text)) catch {
        _pl_write_err("error: could not convert string to float: '{s}'\\n", .{text});
        std.process.exit(1);
    };
}

/// `{}` on an f64 prints like the reference: `{d}` already gives the shortest
/// round-trip decimal, but it drops the fraction on whole numbers, so `5`
/// becomes `5.0` here.  A ring of buffers keeps several floats alive in one call.
var _pl_f64_slots: [8][64]u8 = undefined;
var _pl_f64_next: usize = 0;

/// Python spells very large and very small floats with an exponent, and pads it
/// to two digits: `1e+20`, `1.5e-05`.  Zig writes `1e20` and `1.5e-5`.
fn _pl_f64_exp(value: f64, buf: *[64]u8) []const u8 {
    var tmp: [48]u8 = undefined;
    const text = std.fmt.bufPrint(&tmp, "{e}", .{value}) catch return "?";
    var at: usize = 0;
    var index: usize = 0;
    while (index < text.len and text[index] != 'e') : (index += 1) {
        buf[at] = text[index];
        at += 1;
    }
    if (index >= text.len) return buf[0..at];
    buf[at] = 'e';
    at += 1;
    var rest = text[index + 1 ..];
    var negative = false;
    if (rest.len > 0 and (rest[0] == '-' or rest[0] == '+')) {
        negative = rest[0] == '-';
        rest = rest[1..];
    }
    buf[at] = if (negative) '-' else '+';
    at += 1;
    if (rest.len < 2) {
        buf[at] = '0';
        at += 1;
    }
    for (rest) |ch| {
        buf[at] = ch;
        at += 1;
    }
    return buf[0..at];
}

fn _pl_f64(value: f64) []const u8 {
    const buf = &_pl_f64_slots[_pl_f64_next];
    _pl_f64_next = (_pl_f64_next + 1) % _pl_f64_slots.len;
    if (std.math.isNan(value)) return "nan";
    if (std.math.isInf(value)) return if (value > 0) "inf" else "-inf";
    const magnitude = @abs(value);
    if (value != 0 and (magnitude >= 1e16 or magnitude < 1e-4)) {
        return _pl_f64_exp(value, buf);
    }
    // Shortest decimal that still reads back as this f64, which is what the
    // reference prints: `{d}` alone truncates to a shorter, unequal decimal.
    var decimals: usize = 1;
    while (decimals <= 17) : (decimals += 1) {
        const text = std.fmt.bufPrint(buf, "{d:.[1]}", .{ value, decimals }) catch return "?";
        const parsed = std.fmt.parseFloat(f64, text) catch continue;
        if (parsed == value) return text;
    }
    const text = std.fmt.bufPrint(buf, "{d}", .{value}) catch return "?";
    var integral = true;
    for (text) |ch| {
        if (ch == '.' or ch == 'e' or ch == 'E' or ch == 'n' or ch == 'i') {
            integral = false;
            break;
        }
    }
    if (integral and text.len + 2 <= buf.len) {
        buf[text.len] = '.';
        buf[text.len + 1] = '0';
        return buf[0 .. text.len + 2];
    }
    return text;
}

fn _Vec(comptime T: type) type {
    return struct {
        const Self = @This();
        data: []T = &.{},
        len: usize = 0,
        cap: usize = 0,

        fn from(items: []const T) Self {
            var out = Self{};
            if (items.len == 0) return out;
            const memory = std.heap.page_allocator.alloc(T, items.len) catch unreachable;
            @memcpy(memory, items);
            out.data = memory;
            out.len = items.len;
            out.cap = items.len;
            return out;
        }

        fn reserve(self: *Self, need: usize) void {
            if (self.cap >= need) return;
            var cap: usize = if (self.cap == 0) 4 else self.cap;
            while (cap < need) cap *= 2;
            const memory = std.heap.page_allocator.alloc(T, cap) catch unreachable;
            if (self.len > 0) @memcpy(memory[0..self.len], self.data[0..self.len]);
            self.data = memory;
            self.cap = cap;
        }

        fn push(self: *Self, item: T) void {
            self.reserve(self.len + 1);
            self.data[self.len] = item;
            self.len += 1;
        }

        fn pop(self: *Self) ?T {
            if (self.len == 0) return null;
            self.len -= 1;
            return self.data[self.len];
        }

        fn first(self: Self) ?T {
            if (self.len == 0) return null;
            return self.data[0];
        }

        fn last(self: Self) ?T {
            if (self.len == 0) return null;
            return self.data[self.len - 1];
        }

        fn get(self: Self, index: i64) ?T {
            if (index < 0) return null;
            if (index >= @as(i64, @intCast(self.len))) return null;
            return self.data[@intCast(index)];
        }

        fn count(self: Self) i64 {
            return @intCast(self.len);
        }
    };
}

fn _Res(comptime T: type) type {
    return struct {
        const Self = @This();
        ok: bool,
        value: T,
        code: i64,

        fn unwrap(self: Self) T {
            if (!self.ok) @panic("unwrap on an Err Result");
            return self.value;
        }

        fn unwrapOr(self: Self, fallback: T) T {
            return if (self.ok) self.value else fallback;
        }
    };
}

fn _pl_ok(comptime T: type, value: T) _Res(T) {
    return .{ .ok = true, .value = value, .code = 0 };
}

fn _pl_err(comptime T: type, code: i64) _Res(T) {
    return .{ .ok = false, .value = undefined, .code = code };
}

fn _pl_upper(text: [:0]const u8) [:0]const u8 {
    const out = std.heap.page_allocator.allocSentinel(u8, text.len, 0) catch unreachable;
    for (text, 0..) |ch, index| {
        out[index] = if (ch >= 'a' and ch <= 'z') ch - 32 else ch;
    }
    return out;
}
"""


class ZigLane(Lane):
    """Emit a Zig translation unit from the shared IR."""

    name = "zig"
    capabilities = CAPABILITIES

    def __init__(self) -> None:
        self.module: irl.Module | None = None
        self.body = Emitter()
        self.out = self.body
        self.struct_fields: dict[str, list[tuple[str, Ty]]] = {}
        self.enums: dict[str, list[tuple[str, list[Ty] | None]]] = {}
        self.impls: dict[str, list[irl.IFn]] = {}
        self.ret_ty: Ty | None = None
        self.temps = 0
        self.uses_sleep_ms = False
        self.uses_tasks = False
        self.task_defs: list[str] = []
        self.task_seq = 0

    # -- small utilities -------------------------------------------------

    def fail(self, detail: str, node: object | None = None) -> Exception:
        from compiler.lowering.codegen.base import NotLowered

        return NotLowered(
            self.name,
            type(node).__name__ if node is not None else "construct",
            detail,
            getattr(node, "loc", None),
        )

    def temp(self, hint: str = "t") -> str:
        self.temps += 1
        return f"_{hint}{self.temps}"

    def c_type(self, ty: Ty | None, what: str = "value") -> str:
        if ty is None or ty.kind == "unknown":
            raise self.fail(f"no settled type for {what}")
        if ty.kind == "i64":
            return "i64"
        if ty.kind == "f64":
            return "f64"
        if ty.kind == "bool":
            return "bool"
        if ty.kind == "char":
            return "u8"
        if ty.kind == "str":
            return "[:0]const u8"
        if ty.kind == "unit":
            return "void"
        if ty.kind == "struct":
            found = self.variant_of(ty)
            if found is not None:
                return f"Pl_{found[0]}"
            return f"Pl_{ty.name}"
        if ty.kind in {"vec", "arr"}:
            if not ty.args:
                raise self.fail("a Vec with no element type")
            return f"_Vec({self.c_type(ty.args[0], 'Vec element')})"
        if ty.kind == "opt":
            if not ty.args:
                raise self.fail("an Option with no payload type")
            return f"?{self.c_type(ty.args[0], 'Option payload')}"
        if ty.kind == "result":
            if len(ty.args) != 2:
                raise self.fail("a Result without a value/error pair")
            return f"_Res({self.c_type(ty.args[0], 'Result value')})"
        if ty.kind == "task":
            if not ty.args:
                raise self.fail("a task with no result type")
            payload = ty.args[0]
            if payload.kind == "unknown":
                raise self.fail("no settled type for a task result")
            if payload.kind == "unit":
                return "*_PlTask(i64)"
            return f"*_PlTask({self.c_type(payload, 'task result')})"
        raise self.fail(f"{ty.text} has no Zig spelling in this lane")

    def variant_of(self, ty: Ty | None) -> tuple[str, int, str] | None:
        if ty is None or ty.kind != "struct" or "::" not in ty.name:
            return None
        owner, _, variant = ty.name.rpartition("::")
        for index, (name, _) in enumerate(self.enums.get(owner, [])):
            if name == variant:
                return owner, index, variant
        return None

    # -- entry -----------------------------------------------------------

    def emit(self, module: irl.Module, *, source_name: str = "main.poly") -> str:
        self.module = module
        self.body = Emitter()
        self.out = self.body
        # Flatten `mod` blocks so their items share the same namespace.
        items: list = []

        def _flatten(xs: object) -> None:
            for it in xs or ():
                if isinstance(it, irl.IMod):
                    _flatten(getattr(it, "items", None))
                else:
                    items.append(it)

        _flatten(module.items)
        self.units = unit_scales(items)
        self.struct_fields = {}
        self.enums = {}
        self.impls = {}
        self.ret_ty = None
        self.temps = 0
        self.uses_sleep_ms = False
        self.uses_tasks = False
        self.task_defs = []
        self.task_seq = 0

        for item in items:
            if isinstance(item, irl.IStruct):
                if item.generics:
                    raise self.fail(
                        "a generic struct needs monomorphisation first", item
                    )
                self.struct_fields[item.name] = [
                    (name, ty.ty if ty.ty is not None else Ty("unknown"))
                    for name, ty, _ in item.fields
                ]
            elif isinstance(item, irl.IEnum):
                self.enums[item.name] = [
                    (
                        name,
                        None
                        if payload is None
                        else [
                            entry.ty if entry.ty is not None else Ty("unknown")
                            for entry in payload
                        ],
                    )
                    for name, payload in item.variants
                ]
            elif isinstance(item, irl.IImpl):
                key = self.impl_key(item.ty.ty, item)
                self.impls.setdefault(key, []).extend(item.methods)

        for item in items:
            if isinstance(item, (irl.IStruct, irl.IEnum)):
                continue
            if isinstance(item, irl.IFn):
                self.function(item)
            elif isinstance(item, irl.IImpl):
                owner = item.ty.ty
                assert owner is not None
                for method in item.methods:
                    self.method(method, owner)
            elif isinstance(item, irl.IConst):
                self.const(item)
            elif isinstance(item, irl.IUnit):
                self.body.line(f"// unit {item.name}: erased before code generation")
            elif isinstance(
                item, (irl.ITypeAlias, irl.IUse, irl.IImport, irl.IInclude, irl.ITrait)
            ):
                self.body.line(
                    f"// {type(item).__name__} {getattr(item, 'name', '')}: no Zig form"
                )
            elif isinstance(item, irl.IError):
                raise self.fail(
                    "`exception` needs the catch path this lane omits", item
                )
            else:
                raise self.fail("this item has no Zig form in this lane", item)

        parts = [
            f"// Lowered from {source_name} by the shared lowering layer.",
            _PRELUDE,
            "",
        ]
        if self.uses_sleep_ms:
            parts.append(_SLEEP_HELPER)
        if self.uses_tasks:
            parts.append(_TASK_HELPER)
        if self.task_defs:
            parts.append("\n".join(self.task_defs))
            parts.append("")
        declarations = self.declarations()
        if declarations:
            parts.append(declarations)
            parts.append("")
        parts.append(self.body.text().rstrip("\n"))
        parts.append("")
        parts.append(self.entry(module))
        return "\n".join(parts).rstrip("\n") + "\n"

    def declarations(self) -> str:
        out = Emitter()
        for name, variants in self.enums.items():
            out.line(f"const Pl_{name} = union(enum) {{")
            with out.indent():
                for variant, payload in variants:
                    if payload is None:
                        out.line(f"{variant},")
                        continue
                    storage = ", ".join(
                        self.c_type(ty, f"{name}::{variant}") for ty in payload
                    )
                    out.line(f"{variant}: {storage},")
            out.line("};")
        for name, fields in self.struct_fields.items():
            if not fields:
                out.line(f"const Pl_{name} = struct {{}};")
                continue
            out.line(f"const Pl_{name} = struct {{")
            with out.indent():
                for field_name, ty in fields:
                    if ty.kind == "unit":
                        out.line(f"// {field_name}: unit has no storage")
                        continue
                    out.line(
                        f"{field_name}: {self.c_type(ty, f'field {name}.{field_name}')},"
                    )
            out.line("};")
        return out.text().rstrip("\n")

    def entry(self, module: irl.Module) -> str:
        out = Emitter()
        main = next((fn for fn in module.functions() if fn.name == "main"), None)
        if main is None:
            out.line("pub fn main() void {}")
            return out.text().rstrip("\n")
        out.line("pub fn main() void {")
        with out.indent():
            ret = main.ret.ty if main.ret is not None else Ty("unit")
            if ret is None or ret.kind == "unit":
                out.line("pl_main();")
            else:
                out.line(
                    f"const result: {self.c_type(ret, 'main return')} = pl_main();"
                )
                out.line(f'_pl_write("{self.format_for(ret)}\\n", .{{result}});')
        out.line("}")
        return out.text().rstrip("\n")

    # -- functions -------------------------------------------------------

    def _contains_yield(self, node: object) -> bool:
        if node is None:
            return False
        if isinstance(node, irl.EYield) or isinstance(node, irl.EYieldFrom):
            return True
        if isinstance(node, (list, tuple)):
            return any(self._contains_yield(x) for x in node)
        if hasattr(node, "__dataclass_fields__"):
            for field_name in node.__dataclass_fields__:
                if self._contains_yield(getattr(node, field_name)):
                    return True
        return False

    def function(self, fn: irl.IFn) -> None:
        if getattr(fn, "is_async", False) and self._contains_yield(fn.body):
            raise self.fail(
                "async generators need a suspended frame, which this lane does not model",
                fn,
            )
        if fn.body is None:
            raise self.fail("a bodyless declaration is a foreign import", fn)
        name = "pl_main" if fn.name == "main" else fn.name
        ret = fn.ret.ty if fn.ret is not None else Ty("unit")
        if ret is None:
            ret = Ty("unit")
        self.ret_ty = ret
        params = self.parameters(fn)
        self.scopes = [{param.name for param in fn.params}]
        self.out.line(f"fn {name}({params}) {self.c_type(ret, 'return type')} {{")
        with self.out.indent():
            self.block_stmts(fn.body)
            if fn.body.tail is not None:
                if ret.kind == "unit":
                    self.expr_statement(fn.body.tail)
                else:
                    tail = self.value(fn.body.tail, ret)
                    self.out.line(f"return {self.wrap_to(ret, tail)};")
        self.out.line("}")
        self.out.blank()

    def method(self, fn: irl.IFn, owner: Ty) -> None:
        if fn.body is None:
            raise self.fail("a bodyless method", fn)
        ret = fn.ret.ty if fn.ret is not None else Ty("unit")
        if ret is None:
            ret = Ty("unit")
        self.ret_ty = ret
        self.scopes = [{param.name for param in fn.params} | {"self"}]
        params = self.parameters(fn, owner=owner)
        self.out.line(
            f"fn Pl_{self.impl_key(owner, fn)}_{fn.name}({params})"
            f" {self.c_type(ret, 'method return')} {{"
        )
        with self.out.indent():
            # The signature always carries `self`, and a method that ignores its
            # receiver is legal: a body that never names it would otherwise be
            # rejected as an unused parameter.
            if not _mentions_self(fn.body):
                self.out.line("_ = self;")
            self.block_stmts(fn.body)
            if fn.body.tail is not None:
                if ret.kind == "unit":
                    self.expr_statement(fn.body.tail)
                else:
                    tail = self.value(fn.body.tail, ret)
                    self.out.line(f"return {self.wrap_to(ret, tail)};")
        self.out.line("}")
        self.out.blank()

    def parameters(self, fn: irl.IFn, owner: Ty | None = None) -> str:
        rendered = []
        for param in fn.params:
            if param.name == "self":
                if owner is None:
                    raise self.fail("`self` outside an impl block", fn)
                rendered.append(f"self: {self.self_type(owner, fn)}")
                continue
            ty = param.ty.ty if param.ty is not None else None
            rendered.append(
                f"{param.name}: {self.c_type(ty, f'parameter {param.name}')}"
            )
        if owner is not None and "self" not in [param.name for param in fn.params]:
            rendered.insert(0, f"self: {self.self_type(owner, fn)}")
        return ", ".join(rendered)

    def const(self, item: irl.IConst) -> None:
        ty = (
            item.ty.ty
            if item.ty is not None
            else (item.value.ty if item.value is not None else None)
        )
        code = self.value(item.value, ty) if item.value is not None else "undefined"
        self.body.line(f"const {item.name}: {self.c_type(ty, 'const type')} = {code};")

    # -- statements ------------------------------------------------------

    def block_stmts(self, block: irl.Block) -> None:
        # A block opens a scope: a name declared inside it may be reused by a
        # sibling block, but not by a block nested in it.
        self.scopes.append(set())
        try:
            for stmt in block.stmts:
                self.stmt(stmt)
        finally:
            self.scopes.pop()

    def expr_statement(self, expr: irl.Expr | None) -> None:
        code = self.expr(expr)
        if not code:
            return
        if code.startswith(("if ", "while ", "for ", "switch ", "{ ")):
            self.out.line(code)
        else:
            self.out.line(f"{code};")

    def stmt(self, stmt: irl.Stmt) -> None:
        if isinstance(stmt, irl.SLet):
            self.stmt_let(stmt)
            return
        if isinstance(stmt, irl.SExpr):
            self.expr_statement(stmt.expr)
            return
        if isinstance(stmt, irl.SGuardCheck):
            cond = self.expr(stmt.cond)
            self.out.line(f"if (!({cond})) {{")
            with self.out.indent():
                self.block_stmts(stmt.else_block)
            self.out.line("}")
            return
        if isinstance(stmt, irl.SGuardBind):
            self.guard_bind(stmt)
            return
        if isinstance(stmt, irl.SDefer):
            self.defer_stmt(stmt)
            return
        raise self.fail("errdefer/catch need the exit path this lane omits", stmt)

    def defer_stmt(self, stmt: irl.SDefer) -> None:
        """Emit Zig's own `defer`, which is the same statement.

        Zig runs a `defer` when the enclosing block ends, on every exit path —
        fall-through, `return`, `break`, `continue` and a propagated error —
        which is the promise `defer` makes here. The block boundary this lane
        emits for a Polyglot block is a real Zig block (`block_text` /
        `block_value`), so the scope a `defer` belongs to is the same one.
        """
        body = stmt.body
        if isinstance(body, irl.Block):
            self.out.line(f"defer {self.block_text('{', body)}")
            return
        code = self.expr(body)
        if not code:
            return
        if code.startswith(("if ", "while ", "for ", "switch ", "{ ")):
            self.out.line(f"defer {code}")
        else:
            self.out.line(f"defer {code};")

    def diverges(self, lines: list[str] | None = None) -> bool:
        """Does this block end in a statement that leaves control flow?"""
        source = list(self.out._lines) if lines is None else lines
        for line in reversed(source):
            text = line.strip()
            if not text:
                continue
            return text.startswith(
                ("return", "break", "continue", "unreachable", "@panic")
            )
        return False

    def render_stmts(self, block: irl.Block) -> list[str]:
        buffer = Emitter()
        previous = self.out
        self.out = buffer
        try:
            self.block_stmts(block)
        finally:
            self.out = previous
        return [line.strip() for line in buffer.text().splitlines() if line.strip()]

    def guard_bind(self, stmt: irl.SGuardBind) -> None:
        ty = stmt.value.ty or Ty("unknown")
        if ty.kind != "opt":
            raise self.fail("guard let over a non-Option value", stmt)
        payload = ty.args[0] if ty.args else Ty("unknown")
        name = self.payload_name(stmt.pattern, ty)
        if name is None:
            raise self.fail("guard let with a pattern that binds no single name", stmt)
        body = self.render_stmts(stmt.else_block)
        if self.diverges(body):
            self.out.line(
                f"const {name}: {self.c_type(payload, 'guard payload')} = {self.expr(stmt.value)} orelse {{"
            )
            with self.out.indent():
                for line in body:
                    self.out.line(line)
            self.out.line("};")
            return
        self.out.line(
            f"const {name}: {self.c_type(payload, 'guard payload')} = {self.expr(stmt.value)} orelse orelse_blk: {{"
        )
        with self.out.indent():
            for line in body:
                self.out.line(line)
            self.out.line("break :orelse_blk unreachable;")
        self.out.line("};")

    def payload_name(self, pattern: irl.Pat, ty: Ty | None) -> str | None:
        """The single name a `Some(x)`-shaped pattern binds."""
        if isinstance(pattern, irl.PIdent):
            return pattern.name
        if (
            isinstance(pattern, irl.PEnum)
            and len(pattern.args) == 1
            and isinstance(pattern.args[0], irl.PIdent)
        ):
            return pattern.args[0].name
        if isinstance(pattern, irl.PPath):
            return None
        return None

    def stmt_let(self, stmt: irl.SLet) -> None:
        if stmt.bang:
            raise self.fail(
                "`let!` needs a scope construct this lane has not lowered", stmt
            )
        if stmt.value is None:
            raise self.fail("a binding without a value", stmt)
        if not isinstance(stmt.pattern, irl.PIdent):
            raise self.fail(
                "a destructuring binding other than `let Some(x) = ..`", stmt
            )
        declared = (
            stmt.ty.ty if stmt.ty is not None and stmt.ty.ty is not None else None
        )
        ty = declared or (stmt.pattern.ty or stmt.value.ty)
        if any(stmt.pattern.name in scope for scope in self.scopes):
            # Zig rejects a local that shadows an outer one, and renaming would
            # have to rewrite every reference in the scope. Until the lane has a
            # scope-aware renamer, saying so beats emitting code Zig refuses.
            raise self.fail(
                f"a local `{stmt.pattern.name}` that shadows an outer one", stmt
            )
        self.scopes[-1].add(stmt.pattern.name)
        keyword = "var" if (stmt.mutable or stmt.pattern.mutable) else "const"
        code = self.wrap_to(declared, self.value(stmt.value, ty))
        self.out.line(
            f"{keyword} {stmt.pattern.name}: {self.c_type(ty, f'local {stmt.pattern.name}')} = {code};"
        )
        # Zig rejects a local nobody reads; taking its address counts as a use
        # and keeps the declaration (and its drop) in place.
        self.out.line(f"_ = &{stmt.pattern.name};")

    # -- coercion at a known type ---------------------------------------

    def value(self, expr: irl.Expr | None, ty: Ty | None) -> str:
        if expr is not None and ty is not None:
            if ty.kind == "opt" and isinstance(expr, irl.ENone):
                return "null"
            if ty.kind == "opt" and isinstance(expr, irl.ESome):
                return self.expr(expr.value)
            if ty.kind == "result" and isinstance(expr, irl.EOk):
                return f"_pl_ok({self.c_type(ty.args[0], 'Result value')}, {self.expr(expr.value)})"
            if ty.kind == "result" and isinstance(expr, irl.EErr):
                return f"_pl_err({self.c_type(ty.args[0], 'Result value')}, {self.expr(expr.value)})"
            if ty.kind in {"vec", "arr"} and isinstance(expr, irl.EArray):
                return self.array_value(expr)
        return self.expr(expr)

    def array_value(self, expr: irl.EArray) -> str:
        if not expr.elems:
            raise self.fail("an empty array literal has no Zig form", expr)
        element = expr.elems[0].ty
        storage = self.c_type(element, "array element")
        items = ", ".join(self.value(item, element) for item in expr.elems)
        return f"_Vec({storage}).from(&[_]{storage}{{ {items} }})"

    # -- expressions -----------------------------------------------------

    def expr(self, expr: irl.Expr | None) -> str:
        if expr is None:
            return ""
        kind = type(expr)
        if kind is irl.EInt:
            return str(expr.value)
        if kind is irl.EFloat:
            # Typed, or Zig folds the literal as comptime_float (f128) and
            # `0.1 + 0.2` rounds differently from every other lane.
            return f"@as(f64, {expr.value!r})"
        if kind is irl.EBool:
            return "true" if expr.value else "false"
        if kind is irl.EChar:
            value = ord(expr.value[0]) if expr.value else 0
            return f"@as(u8, {value})"
        if kind is irl.EStr:
            return self.string_literal(expr.value)
        if kind is irl.EVar:
            return expr.name
        if kind is irl.EPath:
            found = self.variant_of(expr.ty)
            if found is not None:
                return f"Pl_{found[0]}.{found[2]}"
            raise self.fail("a path expression that is not an enum variant", expr)
        if kind is irl.ESome:
            ty = expr.ty
            if ty is None or ty.kind != "opt":
                raise self.fail(
                    "`Some` whose payload type the shared pass did not settle", expr
                )
            return self.value(expr.value, ty.args[0])
        if kind is irl.ENone:
            return "null"
        if kind is irl.EBinary:
            return self.expr_binary(expr)
        if kind is irl.EUnary:
            operand = self.expr(expr.operand)
            if expr.op in {"&", "&mut", "*"}:
                return operand
            if expr.op == "!":
                return f"(!{operand})"
            return f"(-{operand})"
        if kind is irl.EAssign:
            owned = expr.target.ty if isinstance(expr.target, irl.EVar) else None
            return (
                f"{self.expr(expr.target)} = "
                f"{self.wrap_to(owned, self.expr(expr.value))}"
            )
        if kind is irl.ECompoundAssign:
            target = self.expr(expr.target)
            value = self.expr(expr.value)
            op = expr.op.rstrip("=")
            if (
                isinstance(expr.target, irl.EVar)
                and expr.target.ty is not None
                and expr.target.ty.wraps
            ):
                # One statement: wrap the 64-bit sum back to the declared width.
                # `+%` because the plain operator traps on a 64-bit overflow.
                widened = f"{target} {op}% {value}"
                return f"{target} = {self.wrap_to(expr.target.ty, widened)}"
            if expr.target.ty is not None and expr.target.ty.kind == "i64":
                # A 64-bit integer wraps instead of trapping, the way the C
                # lane's register does; a float keeps its plain operator.
                return f"{target} {op}%= {value}"
            return f"{target} {expr.op} {value}"
        if kind is irl.ECall:
            return self.expr_call(expr)
        if kind is irl.EField:
            return f"{self.wrap(expr.receiver)}.{expr.name}"
        if kind is irl.EMethod:
            return self.expr_method(expr)
        if kind is irl.EOptChain:
            return self.expr_chain(expr)
        if kind is irl.EStructInit:
            return self.struct_value(expr.path, expr.fields, expr.rest)
        if kind is irl.EStructUpdate:
            return self.struct_update(expr)
        if kind is irl.EArray:
            return self.array_value(expr)
        if kind is irl.EIndex:
            return f"{self.wrap(expr.receiver)}.data[@intCast({self.expr(expr.index)})]"
        if kind is irl.EIf:
            return self.expr_if(expr)
        if kind is irl.EIfLet:
            return self.expr_iflet(expr)
        if kind is irl.EMatch:
            return self.expr_match(expr)
        if kind is irl.EBlock:
            return self.block_value(expr.body, expr.ty or Ty("unit"))
        if kind is irl.ELoop:
            return self.block_text("while (true) {", expr.body)
        if kind is irl.EWhile:
            return self.block_text(f"while ({self.expr(expr.cond)}) {{", expr.body)
        if kind is irl.EFor:
            return self.expr_for(expr)
        if kind is irl.EWhileLet:
            return self.expr_while_let(expr)
        if kind is irl.EReturn:
            if expr.value is None:
                return "return"
            # The declared return type is the context `Ok`/`Err`/`None` needs;
            # left out, they fall through to a payload type nothing settled.
            return f"return {self.wrap_to(self.ret_ty, self.value(expr.value, self.ret_ty))}"
        if kind is irl.EBreak:
            if expr.label is not None:
                return f"break :{expr.label}"
            return "break"
        if kind is irl.EContinue:
            return "continue"
        if kind is irl.EMacro:
            return self.expr_macro(expr)
        if kind is irl.ECast:
            return self.expr_cast(expr)
        if kind is irl.ETryOp:
            return self.expr_try(expr)
        if kind is irl.EOk:
            ty = expr.ty
            if ty is None or ty.kind != "result":
                raise self.fail("`Ok` whose type the shared pass did not settle", expr)
            return f"_pl_ok({self.c_type(ty.args[0], 'Result value')}, {self.expr(expr.value)})"
        if kind is irl.EErr:
            ty = expr.ty
            if ty is None or ty.kind != "result":
                raise self.fail("`Err` whose type the shared pass did not settle", expr)
            return f"_pl_err({self.c_type(ty.args[0], 'Result value')}, {self.expr(expr.value)})"
        if kind is irl.ERaise:
            raise self.fail("`raise` needs the catch path this lane omits", expr)
        if kind in (irl.EYield, irl.EYieldFrom):
            raise self.fail(
                "a generator needs a suspended frame, which this lane does not model",
                expr,
            )
        if kind is irl.EAwait:
            inner_ty = expr.expr.ty if expr.expr is not None else None
            if inner_ty is not None and inner_ty.kind == "task" and inner_ty.args:
                payload = inner_ty.args[0]
                inner = self.expr(expr.expr)
                if payload.kind == "unit":
                    return f"blk: {{ _ = _pl_task_join(i64, {inner}); }}"
                return f"_pl_task_join({self.c_type(payload, 'task result')}, {inner})"
            # In this lane's synchronous subset an await just evaluates the
            # inner future, which has already run to completion.
            return self.expr(expr.expr)
        raise self.fail("this expression has no Zig form in this lane", expr)

    def string_literal(self, text: str) -> str:
        out = ['"']
        for char in text:
            if char == "\\":
                out.append("\\\\")
            elif char == '"':
                out.append('\\"')
            elif char == "\n":
                out.append("\\n")
            elif char == "\t":
                out.append("\\t")
            elif ord(char) < 32:
                out.append(f"\\x{ord(char):02x}")
            else:
                out.append(char)
        out.append('"')
        return "".join(out)

    def wrap(self, expr: irl.Expr | None) -> str:
        code = self.expr(expr)
        if isinstance(
            expr,
            (
                irl.EBinary,
                irl.EUnary,
                irl.EIf,
                irl.EMatch,
                irl.EBlock,
                irl.EAssign,
                irl.ECast,
            ),
        ):
            return f"({code})"
        return code

    def expr_binary(self, expr: irl.EBinary) -> str:
        return self.wrapped(expr, self.binary_code(expr))

    def wrapped(self, expr: irl.Expr, code: str) -> str:
        """Truncate a narrow integer result to the width the IR carries."""
        return self.wrap_to(expr.ty, code)

    def wrap_to(self, ty: Ty | None, code: str) -> str:
        """Truncate a value at the width `ty` declares, if it declares one.

        A narrow type owns its value on every path in — the binding, an
        assignment and a `return` — which is what the reference lane does, so
        `let a: i8 = 200` answers -56 here too.
        """
        if ty is None or not ty.wraps:
            return code
        return f"_pl_wrap_{ty.int_spelling}({code})"

    def binary_code(self, expr: irl.EBinary) -> str:
        left = self.expr(expr.left)
        right = self.expr(expr.right)
        op = expr.op
        if op == "&&":
            return f"({left} and {right})"
        if op == "||":
            return f"({left} or {right})"
        left_ty = expr.left.ty or Ty("unknown")
        if op == "%" and left_ty.kind != "f64":
            # Zig's `%` keeps the divisor's sign; the language (and every other
            # lane) takes the dividend's, which is `@rem`.
            return f"@rem({left}, {right})"
        if op in {"==", "!="} and left_ty.kind == "str":
            comparison = f"std.mem.eql(u8, {left}, {right})"
            return f"({comparison})" if op == "==" else f"(!{comparison})"
        if op in {"+", "-", "*"}:
            ty = expr.ty
            if ty is not None and ty.kind == "i64" and not ty.wraps:
                # A 64-bit result wraps the way a register does.  Zig's plain
                # `+` traps on overflow in a safe build, and the C99 lane (and
                # the machine under it) already wraps here, so the trapping
                # operator is the one this lane cannot use.
                op += "%"
        return f"({left} {op} {right})"

    def expr_call(self, expr: irl.ECall) -> str:
        found = self.variant_of(expr.ty)
        if found is not None:
            owner, _, variant = found
            payload = dict(self.enums[owner]).get(variant)
            args = ", ".join(self.expr(arg) for arg in expr.args)
            if payload is None:
                return f"Pl_{owner}.{variant}"
            if len(payload) == 1:
                return f"Pl_{owner}{{ .{variant} = {args} }}"
            return f"Pl_{owner}{{ .{variant} = .{{ {args} }} }}"
        name = ""
        if isinstance(expr.callee, irl.EVar):
            name = expr.callee.name
        elif isinstance(expr.callee, irl.EPath):
            name = "::".join(expr.callee.segments)
        if name in {"print", "println"}:
            return self.printf(expr.args)
        if name in {"int", "float"} and len(expr.args) == 1:
            # A conversion, not a call: `int(x)` narrows to the lane's integer
            # spelling and `float(x)` widens to f64. Zig refuses the two
            # spellings that cross the integer/float line, so the source type
            # picks the builtin. A string argument needs a parse the lane does
            # not carry yet.
            arg = expr.args[0]
            kind = arg.ty.kind if arg.ty is not None else "i64"
            if kind == "str":
                helper = "_pl_int_of_str" if name == "int" else "_pl_float_of_str"
                return f"{helper}({self.expr(arg)})"
            value = self.expr(arg)
            if name == "int":
                if kind == "f64":
                    return f"@as(i64, @intFromFloat({value}))"
                return f"@as(i64, {value})"
            if kind == "f64":
                return f"@as(f64, {value})"
            return f"@as(f64, @floatFromInt({value}))"
        if name == "block_on":
            if len(expr.args) != 1:
                raise self.fail("`block_on` takes one future", expr)
            self.uses_tasks = True
            ty = expr.ty if (expr.ty is not None and expr.ty.is_known) else None
            if ty is None:
                ty = expr.args[0].ty
            if ty is None or not ty.is_known:
                raise self.fail("`block_on` result type was not settled", expr)
            inner = self.expr(expr.args[0])
            if ty.kind == "unit":
                return f"blk: {{ {inner}; _pl_drain(); }}"
            label = self.temp("blk")
            temp = self.temp("b")
            return (
                f"{label}: {{ const {temp}: {self.c_type(ty, 'block_on value')} = {inner}; "
                f"_pl_drain(); break :{label} {temp}; }}"
            )
        if name == "sleep_ms":
            if len(expr.args) != 1:
                raise self.fail("`sleep_ms` takes one duration", expr)
            self.uses_sleep_ms = True
            return f"_pl_sleep_ms({self.expr(expr.args[0])})"
        if name == "timeout":
            if len(expr.args) != 2:
                raise self.fail("`timeout` takes a duration and a future", expr)
            ty = expr.ty
            if ty is None or ty.kind != "result" or not ty.args:
                raise self.fail("`timeout` result type was not settled", expr)
            return (
                f"_pl_ok({self.c_type(ty.args[0], 'timeout value')}, "
                f"{self.expr(expr.args[1])})"
            )
        if name == "spawn":
            return self.spawn_handle(expr)
        callee = "pl_main" if name == "main" else self.expr(expr.callee)
        args = ", ".join(self.expr(arg) for arg in expr.args)
        return f"{callee}({args})"

    def spawn_handle(self, expr: irl.ECall) -> str:
        """A lazy task handle. The child runs on its first await or drain."""
        self.uses_tasks = True
        if len(expr.args) != 1:
            raise self.fail("`spawn` takes one future", expr)
        future = expr.args[0]
        if not isinstance(future, irl.ECall):
            raise self.fail("`spawn` needs a call to a named function in this lane", expr)
        callee = future.callee
        if not isinstance(callee, irl.EVar):
            raise self.fail("`spawn` needs a call to a named function in this lane", expr)
        func = "pl_main" if callee.name == "main" else callee.name
        result_ty = expr.ty
        if result_ty is None or result_ty.kind != "task" or not result_ty.args:
            raise self.fail("`spawn` result type was not settled", expr)
        payload = result_ty.args[0]
        if payload.kind == "unknown":
            raise self.fail("no settled type for a task result", expr)
        if payload.kind == "unit":
            storage = "i64"
        else:
            storage = self.c_type(payload, "task result")
        self.task_seq += 1
        seq = self.task_seq
        fields: list[str] = []
        assigns: list[str] = []
        for index, arg in enumerate(future.args):
            arg_ty = arg.ty or Ty("unknown")
            arg_storage = self.c_type(arg_ty, f"spawn argument {index}")
            fields.append(f"_{index}: {arg_storage},")
            assigns.append(f"ctx._{index} = {self.value(arg, arg_ty)};")
        if fields:
            ctx_decl = (
                f"const _PlCtx_{seq} = struct {{ " + " ".join(fields) + " };"
            )
        else:
            ctx_decl = f"const _PlCtx_{seq} = struct {{ _unit: u8 }};"
        call_args = ", ".join(
            f"ctx._{index}" for index in range(len(future.args))
        )
        if payload.kind == "unit":
            run_body = f"    {func}({call_args});\n    out.* = 0;"
        else:
            run_body = f"    out.* = {func}({call_args});"
        runner = (
            f"fn _PlTaskRun_{seq}(raw: *anyopaque, out: *{storage}) void {{\n"
            f"    const ctx: *_PlCtx_{seq} = @ptrCast(@alignCast(raw));\n"
            f"{run_body}\n"
            "    std.heap.page_allocator.destroy(ctx);\n"
            "}"
        )
        task_type = f"_PlTask({storage})"
        joiner = (
            f"fn _PlTaskJoin_{seq}(raw: *anyopaque) void {{\n"
            f"    const task: *{task_type} = @ptrCast(@alignCast(raw));\n"
            "    _ = task.join();\n"
            "}"
        )
        self.task_defs.append(ctx_decl + "\n" + runner + "\n" + joiner)
        label = self.temp("blk")
        lines = [
            f"{label}: {{",
            f"    const ctx = std.heap.page_allocator.create(_PlCtx_{seq}) catch unreachable;",
        ]
        lines.extend(f"    {assign}" for assign in assigns)
        lines.extend(
            [
                f"    const task = std.heap.page_allocator.create({task_type}) catch unreachable;",
                f"    task.* = .{{ .done = false, .ctx = @ptrCast(ctx), .run = _PlTaskRun_{seq} }};",
                f"    _pl_pending_add(@ptrCast(task), _PlTaskJoin_{seq});",
                f"    break :{label} task;",
                "}",
            ]
        )
        return " ".join(lines)

    def expr_method(self, expr: irl.EMethod) -> str:
        recv = self.wrap(expr.receiver)
        ty = expr.receiver.ty or Ty("unknown")
        args = [self.expr(arg) for arg in expr.args]
        name = expr.method
        if ty.kind == "opt":
            if name == "unwrap_or":
                return f"({recv} orelse {args[0]})"
            if name in {"unwrap", "expect"}:
                return f'({recv} orelse @panic("unwrap on a None Option"))'
            if name == "is_some":
                return f"({recv} != null)"
            if name == "is_none":
                return f"({recv} == null)"
            raise self.fail(f"`{name}` on {ty.text} has no Zig form", expr)
        if ty.kind == "result":
            if name == "unwrap":
                return f"{recv}.unwrap()"
            if name == "unwrap_or":
                return f"{recv}.unwrapOr({args[0]})"
            if name == "is_ok":
                return f"({recv}.ok)"
            if name == "is_err":
                return f"(!{recv}.ok)"
            raise self.fail(f"`{name}` on {ty.text} has no Zig form", expr)
        if ty.kind == "str":
            if name == "len":
                return f"@as(i64, @intCast({recv}.len))"
            if name == "to_upper":
                return f"_pl_upper({recv})"
            if name in {"trim", "clone", "to_owned", "to_string"}:
                return recv
            if name == "contains":
                return f"(std.mem.indexOf(u8, {recv}, {args[0]}) != null)"
            if name == "starts_with":
                return f"(std.mem.startsWith(u8, {recv}, {args[0]}))"
            if name == "ends_with":
                return f"(std.mem.endsWith(u8, {recv}, {args[0]}))"
            raise self.fail(f"`{name}` on str has no Zig form", expr)
        if ty.kind in {"vec", "arr"}:
            if not ty.args:
                raise self.fail(f"{ty.text} with no element type", expr)
            if name == "len":
                return f"{recv}.count()"
            if name == "push":
                return f"{recv}.push({args[0]})"
            if name == "pop":
                return f"{recv}.pop()"
            if name == "first":
                return f"{recv}.first()"
            if name == "last":
                return f"{recv}.last()"
            if name == "get":
                return f"{recv}.get({args[0]})"
            if name in {"clone", "into_iter"}:
                return recv
            raise self.fail(f"`{name}` on {ty.text} has no Zig form", expr)
        found = self.variant_of(ty)
        if found is not None:
            # An enum value's type is spelled `Colour::Red`, but the method is
            # emitted once per owner (`Pl_Colour_name`), not per variant.
            return f"Pl_{found[0]}_{name}({', '.join([recv] + args)})"
        for owner, methods in self.impls.items():
            if owner == ty.text and name in [method.name for method in methods]:
                return f"Pl_{owner}_{name}({', '.join([recv] + args)})"
        raise self.fail(f"`{name}` on {ty.text} has no Zig form", expr)

    def struct_value(self, path: str, fields, rest: irl.Expr | None) -> str:
        items = ", ".join(f".{name} = {self.expr(value)}" for name, value in fields)
        if rest is None:
            return f"Pl_{path}{{ {items} }}"
        base = self.expr(rest)
        overridden = {name for name, _ in fields}
        copied = ", ".join(
            f".{name} = {base}.{name}"
            for name, _ in self.struct_fields.get(path, [])
            if name not in overridden
        )
        joined = ", ".join(part for part in [items, copied] if part)
        return f"Pl_{path}{{ {joined} }}"

    def struct_update(self, expr: irl.EStructUpdate) -> str:
        ty = expr.base.ty or Ty("unknown")
        if ty.kind != "struct":
            raise self.fail("`with` on a non-struct value", expr)
        base = self.expr(expr.base)
        overridden = {field for field, _ in expr.fields}
        overrides = ", ".join(
            f".{field} = {self.expr(value)}" for field, value in expr.fields
        )
        copied = ", ".join(
            f".{field} = {base}.{field}"
            for field, _ in self.struct_fields.get(ty.name, [])
            if field not in overridden
        )
        joined = ", ".join(part for part in [overrides, copied] if part)
        return f"Pl_{ty.name}{{ {joined} }}"

    def expr_chain(self, expr: irl.EOptChain) -> str:
        base_ty = expr.base.ty or Ty("unknown")
        if base_ty.kind != "opt":
            raise self.fail("a `?.` whose base is not an Option", expr)
        final = self.chain_result_type(expr)
        if not final.is_known:
            raise self.fail(
                "a chain whose payload type the shared pass did not settle", expr
            )
        return self.chain_text(self.expr(expr.base), base_ty, list(expr.steps), final)

    def chain_result_type(self, expr: irl.EOptChain) -> Ty:
        base_ty = expr.base.ty or Ty("unknown")
        current = base_ty.args[0] if base_ty.kind == "opt" and base_ty.args else base_ty
        for step, argument in expr.steps:
            if step == "field":
                current = self.field_type(current, argument)
            elif step == "call":
                current = self.method_type(current, argument[0])
            else:
                current = (
                    current.args[0]
                    if current.kind in {"arr", "vec"} and current.args
                    else Ty("unknown")
                )
        return current

    def chain_text(self, base: str, base_ty: Ty, steps: list, final: Ty) -> str:
        payload = base_ty.args[0] if base_ty.args else Ty("unknown")
        if not steps:
            if payload.kind == "opt":
                return base
            return f"@as(?{self.c_type(payload, 'chain payload')}, {base})"
        step, argument = steps[0]
        remaining = steps[1:]
        capture = self.temp("c")
        if step == "field":
            next_ty = self.field_type(payload, argument)
            if remaining:
                inner = self.chain_text(
                    f"{capture}.{argument}", next_ty, remaining, final
                )
            elif next_ty.kind == "opt":
                inner = f"{capture}.{argument}"
            else:
                inner = (
                    f"@as(?{self.c_type(next_ty, 'chain step')}, {capture}.{argument})"
                )
            return f"(if ({base}) |{capture}| {inner} else null)"
        if step == "call":
            method, args = argument
            rendered = ", ".join(self.expr(arg) for arg in args)
            call = f"Pl_{payload.name}_{method}({capture}{', ' if rendered else ''}{rendered})"
            next_ty = self.method_type(payload, method)
            if remaining:
                inner = self.chain_text(call, next_ty, remaining, final)
            elif next_ty.kind == "opt":
                inner = call
            else:
                inner = f"@as(?{self.c_type(next_ty, 'chain step')}, {call})"
            return f"(if ({base}) |{capture}| {inner} else null)"
        if step == "index":
            return f"(if ({base}) |{capture}| {capture}.data[@intCast({self.expr(argument)})] else null)"
        raise self.fail("a chain index step has no Zig form")

    def field_type(self, ty: Ty, name: str) -> Ty:
        if ty.kind != "struct":
            raise self.fail(f"a field step on {ty.text}")
        for field_name, field_ty in self.struct_fields.get(ty.name, []):
            if field_name == name:
                return field_ty
        raise self.fail(f"`{name}` is not a field on {ty.name}")

    def impl_key(self, owner: Ty | None, item: irl.Node) -> str:
        """The name this lane files an `impl` block's methods under.

        A struct or enum keeps its own name (`Pl_P_get`); anything else a lane
        can spell by value is filed under its spelling, so `#[extend] impl i64`
        becomes `Pl_i64_double`.
        """
        if owner is None:
            raise self.fail("an impl block with no target type", item)
        if owner.kind == "struct":
            return owner.name
        from compiler.lowering.codegen.base import NotLowered

        try:
            self.c_type(owner, "impl target")
        except NotLowered as error:
            raise self.fail(
                f"extension methods on {owner.text}: {error}", item
            ) from None
        return owner.text

    def self_type(self, owner: Ty, node: irl.Node) -> str:
        """The Zig type of `self`: the struct itself, or the scalar itself."""
        if owner.kind == "struct":
            return f"Pl_{owner.name}"
        return self.c_type(owner, "self parameter")

    def method_type(self, ty: Ty, name: str) -> Ty:
        for key, methods in self.impls.items():
            if key != ty.text:
                continue
            for method in methods:
                if method.name == name:
                    return method.ret.ty if method.ret is not None else Ty("unknown")
        raise self.fail(f"`{name}` has no impl on {ty.text}")

    # -- control expressions --------------------------------------------

    def block_text(self, header: str, body: irl.Block) -> str:
        inner = Emitter()
        previous = self.out
        self.out = inner
        try:
            self.block_stmts(body)
        finally:
            self.out = previous
        pieces = [line.strip() for line in inner.text().splitlines() if line.strip()]
        if body.tail is not None:
            tail = self.expr(body.tail)
            if tail:
                pieces.append(
                    tail if tail.startswith(("if ", "while ")) else f"{tail};"
                )
        return f"{header} {' '.join(pieces)} }}"

    def block_value(self, body: irl.Block, ty: Ty) -> str:
        """A block used as a value: a labelled block that breaks with the tail."""
        if ty.kind == "unit":
            return self.block_text("{", body)
        label = self.temp("blk")
        lines = [f"{label}: {{"]
        self.branch_lines(body, ty, label, lines)
        # The net catches a block that falls through the label. A block whose
        # last emitted statement is already a `break :label` cannot fall
        # through, and a statement after it is dead code that zig refuses.
        if not _breaks_out(lines, label):
            lines.append("unreachable;")
        lines.append("}")
        return " ".join(lines)

    def branch_lines(
        self, body: irl.Block, ty: Ty, label: str, lines: list[str]
    ) -> None:
        inner = Emitter()
        previous = self.out
        self.out = inner
        try:
            self.block_stmts(body)
        finally:
            self.out = previous
        for line in inner.text().splitlines():
            if line.strip():
                lines.append(line.strip())
        if body.tail is not None:
            if ty.kind == "unit":
                tail = self.expr(body.tail)
                if tail:
                    lines.append(
                        tail if tail.startswith(("if ", "while ")) else f"{tail};"
                    )
            else:
                lines.append(f"break :{label} {self.value(body.tail, ty)};")

    def expr_if(self, expr: irl.EIf) -> str:
        ty = expr.ty or Ty("unknown")
        cond = self.expr(expr.cond)
        if ty.kind == "unit":
            then = self.block_text("{", expr.then)
            text = f"if ({cond}) {then}"
            if expr.els is not None:
                if isinstance(expr.els, irl.Block):
                    text += f" else {self.block_text('{', expr.els)}"
                else:
                    text += f" else {{ {self.expr(expr.els)}; }}"
            return text
        label = self.temp("blk")
        lines = [f"{label}: {{ if ({cond}) {{"]
        self.branch_lines(expr.then, ty, label, lines)
        if expr.els is not None:
            lines.append("} else {")
            if isinstance(expr.els, irl.Block):
                self.branch_lines(expr.els, ty, label, lines)
            else:
                lines.append(f"break :{label} {self.value(expr.els, ty)};")
        lines.append("} }" if expr.els is not None else "} unreachable; }")
        return " ".join(lines)

    def expr_iflet(self, expr: irl.EIfLet) -> str:
        ty = expr.ty or Ty("unknown")
        value_ty = expr.value.ty or Ty("unknown")
        if value_ty.kind != "opt":
            raise self.fail("`if let` over a non-Option value", expr)
        name = self.payload_name(expr.pattern, value_ty)
        if name is None:
            raise self.fail("`if let` with a pattern that binds no single name", expr)
        labelled = f"|{name}|"
        if ty.kind == "unit":
            text = f"if ({self.expr(expr.value)}) {labelled} {self.block_text('{', expr.then)}"
            if expr.els is not None:
                if isinstance(expr.els, irl.Block):
                    text += f" else {self.block_text('{', expr.els)}"
                else:
                    text += f" else {{ {self.expr(expr.els)}; }}"
            return text
        label = self.temp("blk")
        lines = [f"{label}: {{ if ({self.expr(expr.value)}) {labelled} {{"]
        self.branch_lines(expr.then, ty, label, lines)
        if expr.els is not None:
            lines.append("} else {")
            if isinstance(expr.els, irl.Block):
                self.branch_lines(expr.els, ty, label, lines)
            else:
                lines.append(f"break :{label} {self.value(expr.els, ty)};")
        lines.append("} }" if expr.els is not None else "} unreachable; }")
        return " ".join(lines)

    def expr_for(self, expr: irl.EFor) -> str:
        if expr.label is not None:
            raise self.fail("a labelled for loop", expr)
        if not isinstance(expr.pattern, irl.PIdent):
            raise self.fail("a refutable for-pattern", expr)
        if not isinstance(expr.iter, irl.ERange):
            raise self.fail("for over a non-range iterable", expr)
        start = self.expr(expr.iter.start) if expr.iter.start is not None else "0"
        if expr.iter.end is None:
            raise self.fail("an open-ended range", expr)
        end = self.expr(expr.iter.end)
        op = "<=" if expr.iter.inclusive else "<"
        name = expr.pattern.name
        inner = Emitter()
        previous = self.out
        self.out = inner
        try:
            self.block_stmts(expr.body)
        finally:
            self.out = previous
        pieces = [line.strip() for line in inner.text().splitlines() if line.strip()]
        return f"{{ var {name}: i64 = {start}; while ({name} {op} {end}) : ({name} += 1) {{ {' '.join(pieces)} }} }}"

    def expr_while_let(self, expr: irl.EWhileLet) -> str:
        if expr.label is not None:
            raise self.fail("a labelled while let", expr)
        ty = expr.value.ty or Ty("unknown")
        if ty.kind != "opt":
            raise self.fail("while let over a non-Option value", expr)
        payload = ty.args[0] if ty.args else Ty("unknown")
        name = self.payload_name(expr.pattern, ty)
        if name is None:
            raise self.fail("while let with a pattern that binds no single name", expr)
        subject = self.temp("wl")
        guard = (
            f"if (!({self.expr(expr.guard)})) break; " if expr.guard is not None else ""
        )
        inner = Emitter()
        previous = self.out
        self.out = inner
        try:
            self.block_stmts(expr.body)
        finally:
            self.out = previous
        pieces = [line.strip() for line in inner.text().splitlines() if line.strip()]
        return (
            f"{{ while (true) {{ const {subject}: {self.c_type(ty, 'while let subject')} = {self.expr(expr.value)}; "
            f"const {name}: {self.c_type(payload, 'while let payload')} = {subject} orelse break; "
            f"{guard}{' '.join(pieces)} }} }}"
        )

    def pattern_test(self, pattern: irl.Pat, code: str) -> str:
        if isinstance(pattern, (irl.PWild, irl.PIdent, irl.PBind)):
            return "true"
        if isinstance(pattern, irl.PLit):
            return f"{code} == {self.expr(pattern.value)}"
        if isinstance(pattern, irl.PRange):
            parts = []
            if pattern.start is not None:
                parts.append(f"{code} >= {self.expr(pattern.start)}")
            if pattern.end is not None:
                op = "<=" if pattern.inclusive else "<"
                parts.append(f"{code} {op} {self.expr(pattern.end)}")
            return " and ".join(parts) or "true"
        if isinstance(pattern, irl.POr):
            return " or ".join(
                f"({self.pattern_test(alt, code)})" for alt in pattern.alts
            )
        if isinstance(pattern, irl.PPath):
            leaf = pattern.path.split("::")[-1]
            if leaf == "None":
                return f"({code} == null)"
            if leaf == "Some":
                return f"({code} != null)"
            raise self.fail("this path pattern has no Zig form", pattern)
        raise self.fail("this pattern has no Zig form", pattern)

    def expr_match(self, expr: irl.EMatch) -> str:
        ty = expr.ty or Ty("unknown")
        scratch_ty = expr.scrutinee.ty or Ty("unknown")
        subject = self.temp("ms")
        prefix = f"const {subject}: {self.c_type(scratch_ty, 'match subject')} = {self.expr(expr.scrutinee)}; "
        if scratch_ty.kind == "struct" and self.enums.get(scratch_ty.name):
            return self.match_enum(expr, ty, subject, prefix)
        return self.match_chain(expr, ty, subject, prefix, scratch_ty)

    def match_enum(self, expr: irl.EMatch, ty: Ty, subject: str, prefix: str) -> str:
        """A tagged union is a Zig `switch`: the owner of the tag owns the arms."""
        label = self.temp("blk")
        prongs = []
        default = None
        for arm in expr.arms:
            if arm.guard is not None:
                raise self.fail("an enum arm with a guard", arm)
            if isinstance(arm.pattern, irl.PWild):
                default = arm
                continue
            if not isinstance(arm.pattern, (irl.PEnum, irl.PPath)):
                raise self.fail(
                    "an enum arm that is not a variant pattern", arm.pattern
                )
            variant = arm.pattern.path.split("::")[-1]
            payload = None
            if isinstance(arm.pattern, irl.PEnum) and arm.pattern.args:
                inner = arm.pattern.args[0]
                if not isinstance(inner, irl.PIdent):
                    raise self.fail(
                        "an enum payload pattern other than a name", arm.pattern
                    )
                payload = inner.name
            capture = f"|{payload}|" if payload is not None else ""
            prongs.append(
                f".{variant} => {capture} {{ {self.arm_body(arm.body, ty, label)} }}"
            )
        if default is not None:
            prongs.append(f"else => {{ {self.arm_body(default.body, ty, label)} }}")
        switch = f"switch ({subject}) {{ {', '.join(prongs)} }}"
        if ty.kind == "unit":
            return f"{{ {prefix} {switch} }}"
        # With an `else` prong every path breaks the label, so a following
        # statement would be unreachable code rather than a safety net.
        tail = "" if default is not None else " unreachable;"
        return f"{label}: {{ {prefix} {switch}{tail} }}"

    def arm_body(self, body: irl.Expr, ty: Ty, label: str) -> str:
        if isinstance(body, irl.EBlock):
            if ty.kind == "unit":
                return self.block_text("{", body.body).strip("{} ").strip()
            lines: list[str] = []
            self.branch_lines(body.body, ty, label, lines)
            return " ".join(lines)
        if ty.kind == "unit":
            code = self.expr(body)
            return code if code.startswith(("if ", "while ", "for ")) else f"{code};"
        return f"break :{label} {self.value(body, ty)};"

    def match_chain(
        self, expr: irl.EMatch, ty: Ty, subject: str, prefix: str, scratch_ty: Ty
    ) -> str:
        """Option and integer matches: an `if` ladder over the same subject."""
        label = self.temp("blk")
        arms: list[str] = []
        first = True
        for arm in expr.arms:
            name = None
            is_some = False
            if isinstance(arm.pattern, irl.PEnum) and len(arm.pattern.args) == 1:
                inner = arm.pattern.args[0]
                name = inner.name if isinstance(inner, irl.PIdent) else None
                if name is None:
                    raise self.fail(
                        "an Option payload pattern other than a name", arm.pattern
                    )
                is_some = arm.pattern.path.split("::")[-1] == "Some"
            elif isinstance(arm.pattern, irl.PIdent):
                name = arm.pattern.name
            capture = f"|{name}|" if name is not None else ""
            if is_some:
                head = f"if ({subject}) {capture}"
            else:
                condition = self.pattern_test(arm.pattern, subject)
                if arm.guard is not None:
                    guard = self.expr(arm.guard)
                    condition = (
                        f"({condition}) and ({guard})" if condition != "true" else guard
                    )
                head = f"{'if' if first else 'else if'} ({condition})"
            first = False
            arms.append(f"{head} {{ {self.arm_body(arm.body, ty, label)} }}")
        joined = " ".join(arms)
        if ty.kind == "unit":
            return f"{{ {prefix} {joined} }}"
        # A catch-all arm closes the ladder; without one the label can be
        # reached by falling out, so the net stays.
        closes = any(
            isinstance(arm.pattern, (irl.PIdent, irl.PWild)) for arm in expr.arms
        )
        tail = "" if closes else " unreachable;"
        return f"{label}: {{ {prefix} {joined}{tail} }}"

    # -- printing --------------------------------------------------------

    def format_for(self, ty: Ty | None) -> str:
        if ty is None:
            return "{d}"
        if ty.kind == "i64":
            return "{d}"
        if ty.kind == "f64":
            return "{s}"
        if ty.kind == "bool":
            return "{}"
        if ty.kind == "char":
            return "{c}"
        if ty.kind == "str":
            return "{s}"
        if ty.kind in {"struct", "result"}:
            raise self.fail(f"printing a {ty.text} has no Zig form")
        # A method call carries no settled type through the shared IR, and the
        # C lane prints such a value as an integer; agreeing on `{d}` keeps the
        # two lanes printing the same text rather than one refusing.
        return "{d}"

    def printf(self, args: list[irl.Expr]) -> str:
        values: list[str] = []
        if args and isinstance(args[0], irl.EStr) and len(args) == 1:
            # Nothing to substitute: the text goes through verbatim.
            # A bare `{}` in the template would make `bufPrint` reject the call,
            # so the text travels as an argument instead of as the format.
            literal = self.string_literal(args[0].value)
            return f'_pl_write("{{s}}\\n", .{{ {literal} }})'
        if args and isinstance(args[0], irl.EStr):
            pieces, specs = split_format_fields(args[0].value)
            conversions = [self.format_for(arg.ty) for arg in args[1:]]
            # `{:?}` on a str prints it quoted (debug form).
            for i, (spec, arg) in enumerate(zip(specs, args[1:])):
                if (
                    spec == "?"
                    and arg.ty is not None
                    and arg.ty.kind == "str"
                ):
                    conversions[i] = '"' + conversions[i] + '"'
            if len(conversions) != len(specs):
                raise self.fail(
                    "a format string whose placeholder count does not match its arguments"
                )
            for spec, arg in zip(specs, args[1:]):
                if spec == "":
                    continue
                # `{:?}` on a scalar prints the value, exactly like `{}`; on a
                # string it prints the value quoted (debug form).
                if (
                    spec == "?"
                    and arg.ty is not None
                    and arg.ty.kind in {"i64", "f64", "bool", "char", "str"}
                ):
                    continue
                raise self.fail(f"the format spec `{{:{spec}}}` has no Zig form")
            body = pieces[0]
            for index, conv in enumerate(conversions):
                body += conv + pieces[index + 1]
            body += "\n"
            values = [
                self.printf_value(arg, conv) for arg, conv in zip(args[1:], conversions)
            ]
        else:
            conversions = [self.format_for(arg.ty) for arg in args]
            body = " ".join(conversions) + "\n"
            values = [
                self.printf_value(arg, conv) for arg, conv in zip(args, conversions)
            ]
        return f"_pl_write({self.string_literal(body)}, .{{ {', '.join(values)} }})"

    def printf_value(self, arg: irl.Expr, conversion: str) -> str:
        """The argument for one conversion; floats go through `_pl_f64`."""
        inner = self.expr(arg)
        if conversion == "{s}" and arg.ty is not None and arg.ty.kind == "f64":
            return f"_pl_f64({inner})"
        return inner

    def expr_macro(self, expr: irl.EMacro) -> str:
        name = expr.path.rstrip("!")
        if name in {"println", "print"}:
            return self.printf(expr.args)
        if name == "select":
            return self.select_macro(expr)
        if name == "join":
            raise self.fail(
                "`join!` needs a coroutine runtime, which this lane does not model",
                expr,
            )
        raise self.fail(f"the `{expr.path}` macro has no Zig form", expr)

    def select_macro(self, expr: irl.EMacro) -> str:
        """The first arm runs; later arms stay unstarted (lazy task model)."""
        if expr.select_error:
            raise self.fail(expr.select_error, expr)
        arms = expr.select_arms
        if not arms:
            raise self.fail("`select!` needs at least one arm", expr)
        result_ty = expr.ty
        if result_ty is None or not result_ty.is_known:
            raise self.fail("`select!` result type was not settled", expr)
        binding, future, handler = arms[0]
        if any(binding in scope for scope in self.scopes):
            raise self.fail(
                f"a select arm binding `{binding}` that shadows an outer one", expr
            )
        future_ty = future.ty or Ty("unknown")
        payload = (
            future_ty.args[0]
            if future_ty.kind == "task" and future_ty.args
            else future_ty
        )
        if payload.kind == "unknown":
            raise self.fail("`select!` arm future type was not settled", expr)
        future_code = self.expr(future)
        if future_ty.kind == "task":
            self.uses_tasks = True
            if payload.kind == "unit":
                label = self.temp("blk")
                future_code = (
                    f"{label}: {{ _ = _pl_task_join(i64, {future_code}); "
                    f"break :{label} {{}}; }}"
                )
            else:
                future_code = (
                    f"_pl_task_join({self.c_type(payload, 'select future value')}, "
                    f"{future_code})"
                )
        if payload.kind == "unit":
            future_stmt = f"_ = {future_code};"
        else:
            storage = self.c_type(payload, "select future value")
            future_stmt = f"const {binding}: {storage} = {future_code};"
        label = self.temp("blk")
        self.scopes.append({binding})
        try:
            if result_ty.kind == "unit":
                handler_code = self.expr(handler)
                return (
                    f"({label}: {{ {future_stmt} {handler_code}; }})"
                )
            handler_code = self.value(handler, result_ty)
        finally:
            self.scopes.pop()
        return f"({label}: {{ {future_stmt} break :{label} {handler_code}; }})"

    def expr_cast(self, expr: irl.ECast) -> str:
        target = expr.target.ty
        if target is None:
            raise self.fail("a cast with no settled target type", expr)
        inner = self.expr(expr.expr)
        # `usize`/`isize` settle to i64 in the shared IR, so the spelling is
        # what still says the cast was the range-checked one.
        if expr.target.text == "usize":
            return f"_pl_cast_usize({inner})"
        factor = cast_factor(
            self.units, self.unit_of(expr.expr), target.unit if target else None
        )
        if target.kind == "i64":
            return f"@as(i64, @intCast({inner}))"
        if target.kind == "f64":
            source = expr.expr.ty
            if source is not None and source.kind == "f64":
                scaled = f"@as(f64, {inner})"
            else:
                # `@floatFromInt` carries no result type of its own.
                scaled = f"@as(f64, @floatFromInt({inner}))"
            return scaled if factor == 1.0 else f"({scaled} * {factor!r})"
        if target.kind == "bool":
            return f"({inner} != 0)"
        raise self.fail(f"a cast to {target.text} has no Zig form", expr)

    def expr_try(self, expr: irl.ETryOp) -> str:
        inner = expr.expr.ty
        if inner is None or inner.kind not in {"result", "opt"}:
            raise self.fail("`?` on a value that is not a Result or Option", expr)
        ret = self.ret_ty
        if ret is None or ret.kind != inner.kind:
            raise self.fail(
                "`?` in a function whose return is not a " + inner.kind.capitalize(),
                expr,
            )
        storage = self.temp("q")
        label = self.temp("blk")
        if inner.kind == "result":
            value = self.c_type(inner.args[0], "Result value")
            return (
                f"{label}: {{ const {storage} = {self.expr(expr.expr)}; "
                f"if (!{storage}.ok) return _pl_err({value}, {storage}.code); "
                f"break :{label} {storage}.value; }}"
            )
        return (
            f"{label}: {{ const {storage} = {self.expr(expr.expr)}; "
            f"if ({storage} == null) return null; "
            f"break :{label} {storage}.?; }}"
        )


def _mentions_self(body: irl.Node) -> bool:
    """Whether a method body names its receiver, i.e. whether `self` is used."""
    for node in irl.walk(body):
        if isinstance(node, irl.EVar) and node.name == "self":
            return True
    return False


def _breaks_out(lines: list[str], label: str) -> bool:
    """Whether the emitted block already leaves through `break :label`.

    A trailing `unreachable` after such a break is dead code, and Zig treats
    dead code as an error rather than a warning, so the net has to be paid for
    only where a path can actually fall out.
    """
    for line in reversed(lines):
        text = line.strip()
        if not text:
            continue
        return text.endswith(";") and f"break :{label}" in text
    return False
