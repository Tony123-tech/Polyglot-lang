"""The C99 lane: shared IR -> one `gnu11` translation unit.

This lane needs the types the shared pass already settled: a local becomes a
declaration, an `Option<T>` becomes a tagged struct, a struct stays a struct.
Nothing here infers a type; when a node has no settled type the lane refuses it
by name instead of defaulting to `i64`.

Value-producing constructs become GNU statement expressions (`({ ... })`), so an
`if`, a `match`, a `with` or a `?.` chain reads as one expression in any
position without this lane inventing a second lowering for statements.
"""

from __future__ import annotations

import contextlib

from compiler.lowering import ir as irl
from compiler.lowering.codegen.base import (
    Emitter,
    Lane,
    c_string,
    cast_factor,
    split_format_fields,
    unit_scales,
)
from compiler.lowering.types import Ty, opt

CAPABILITIES = {
    "functions": "scalars, str, structs and Option returns; recursion",
    "scalars": "i64 / bool / f64 / char / str literals and operators",
    "option": "Option over i64/f64/bool/char/str/struct, unwrap/unwrap_or/is_some",
    "optchain": "`?.field` and `?.method(..)` over an Option payload, short-circuit",
    "guard": "guard let and guard cond",
    "with": "record update through a statement expression",
    "units": "unit literal erased to its base value",
    "control": "if / match / loop / while / for-range / break / continue / return",
    "structs": "struct decl, compound literal, field access, impl methods",
    "print": "print / println! through printf",
    "enums": "tagged struct (int tag + payload union), variant literal, match by tag",
    "vectors": "arrays and Vec over i64/f64/bool/char/str, push/pop/first/last/get/len",
    "results": "Result over i64/f64/bool/char/str, unwrap/unwrap_or/is_ok/is_err and `?`",
    "defer": "defer/errdefer via exit-path emission",
    "catch": "no lowering (this lane omits exceptions)",
    "closures": "no lowering (explicit hole)",
}

_INCLUDES = """#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>"""

_CAST_HELPER = """/* `expr as usize` is the one cast the reference range-checks: a negative
   value is refused at run time instead of wrapping, so the lanes refuse it the
   same way rather than letting the C cast wrap to a huge number. */
static unsigned long long _pl_cast_usize(long long value) {
    if (value < 0) {
        fprintf(stderr,
                "error: value %lld does not fit in usize (target width 64-bit)\\n",
                value);
        exit(1);
    }
    return (unsigned long long)value;
}

"""

_CONVERSION_HELPER = """/* `int("42")` is a parse, not a cast: the reference calls Python's own `int()`,
   which skips surrounding space, wants at least one digit, refuses anything
   after it, and rejects a number wider than the lane's i64.  The same three
   rules, spelled with strtoll so the message names the text, not the buffer. */
static const char *_pl_skip_space(const char *text) {
    while (*text == ' ' || *text == '\\t' || *text == '\\n' || *text == '\\r') {
        text += 1;
    }
    return text;
}

static void _pl_reject(const char *kind, const char *text) {
    fprintf(stderr, "error: %s: '%s'\\n", kind, text);
    exit(1);
}

static long long _pl_int_of_str(const char *text) {
    const char *start = _pl_skip_space(text);
    char *end = NULL;
    long long value;
    errno = 0;
    value = strtoll(start, &end, 10);
    if (end == start) {
        _pl_reject("invalid literal for int() with base 10", text);
    }
    if (errno == ERANGE) {
        _pl_reject("int() of a number wider than i64 in", text);
    }
    if (*_pl_skip_space(end) != '\\0') {
        _pl_reject("invalid literal for int() with base 10", text);
    }
    return value;
}

static double _pl_float_of_str(const char *text) {
    const char *start = _pl_skip_space(text);
    char *end = NULL;
    double value;
    errno = 0;
    value = strtod(start, &end);
    if (end == start) {
        _pl_reject("could not convert string to float", text);
    }
    if (*_pl_skip_space(end) != '\\0') {
        _pl_reject("could not convert string to float", text);
    }
    return value;
}

"""

_SLEEP_HELPER = """static void _pl_sleep_ms(long long ms) {
    if (ms < 0) ms = 0;
    usleep((useconds_t)(ms * 1000));
}

"""

_TASK_PENDING_HELPER = """/* Spawned tasks wait here until awaited or drained by block_on(). */
typedef struct { void *task; void (*join)(void *); } _PlPendingTask;
static _PlPendingTask _pl_pending_tasks[256];
static int _pl_pending_count = 0;
static void _pl_pending_add(void *task, void (*join)(void *)) {
    if (_pl_pending_count < 256) {
        _pl_pending_tasks[_pl_pending_count].task = task;
        _pl_pending_tasks[_pl_pending_count].join = join;
        _pl_pending_count += 1;
    }
}
static void _pl_drain(void) {
    int index = 0;
    while (index < _pl_pending_count) {
        _pl_pending_tasks[index].join(_pl_pending_tasks[index].task);
        index += 1;
    }
    _pl_pending_count = 0;
}

"""

_HELPERS = """/* Helpers every program from this lane carries. */
static char *_pl_upper(const char *text) {
    size_t length = strlen(text);
    char *out = (char *)malloc(length + 1);
    size_t index;
    for (index = 0; index < length; index += 1) {
        char ch = text[index];
        out[index] = (ch >= 'a' && ch <= 'z') ? (char)(ch - 32) : ch;
    }
    out[length] = '\\0';
    return out;
}

"""

_CONCAT_HELPER = """/* String concatenation: a fresh malloc'd buffer holding a+b. */
static char *_pl_str_concat(const char *left, const char *right) {
    size_t ll = strlen(left);
    size_t rl = strlen(right);
    char *out = (char *)malloc(ll + rl + 1);
    memcpy(out, left, ll);
    memcpy(out + ll, right, rl + 1);
    return out;
}

"""

_DEBUG_STR_HELPER = r"""/* Debug print for a str: quoted and escaped, matching Rust's `{:?}`. */
static char _pl_debug_str_bufs[8][1024];
static int _pl_debug_str_next = 0;
static const char *_pl_debug_str(const char *s) {
    char *buf = _pl_debug_str_bufs[_pl_debug_str_next++ & 7];
    size_t pos = 0;
    buf[pos++] = '"';
    if (s != NULL) {
        for (const char *p = s; *p != '\0' && pos + 4 < 1024; p++) {
            unsigned char c = (unsigned char)*p;
            if (c == '\\' || c == '"') {
                buf[pos++] = '\\';
                buf[pos++] = (char)c;
            } else if (c == '\n') {
                buf[pos++] = '\\';
                buf[pos++] = 'n';
            } else if (c == '\t') {
                buf[pos++] = '\\';
                buf[pos++] = 't';
            } else if (c == '\r') {
                buf[pos++] = '\\';
                buf[pos++] = 'r';
            } else if (c < 0x20 || c == 0x7f) {
                pos += (size_t)snprintf(buf + pos, 1024 - pos, "\\x%02x", c);
            } else {
                buf[pos++] = (char)c;
            }
        }
    }
    buf[pos++] = '"';
    buf[pos] = '\0';
    return buf;
}

"""


_F64_HELPER = """/* `{}` on an f64 prints the way the reference does: the shortest decimal that
   still round-trips, written in fixed notation unless the decimal exponent is
   below -4 or at/above 17, and always with a fraction or an exponent, so `5.0`
   never comes out as `5`.  `%g` cannot do that on its own: it switches to an
   exponent at its precision, so `250.0` came out as `2.5e+02`.  A rotating
   buffer keeps several floats alive at once. */
static char _pl_f64_slots[8][64];
static int _pl_f64_next = 0;

static const char *_pl_f64(double value) {
    char *buf = _pl_f64_slots[_pl_f64_next++ & 7];
    char work[48];
    char digits[24];
    int count = 0;
    int exponent = 0;
    int negative = 0;
    int at = 0;
    int index;
    int len = 0;
    int precision;
    if (value != value) {
        snprintf(buf, 64, "nan");
        return buf;
    }
    if (value == 0.0) {
        /* No <math.h> here: the lane must link without -lm. */
        snprintf(buf, 64, (1.0 / value) < 0.0 ? "-0.0" : "0.0");
        return buf;
    }
    if (value > 1.7976931348623157e308) {
        snprintf(buf, 64, "inf");
        return buf;
    }
    if (value < -1.7976931348623157e308) {
        snprintf(buf, 64, "-inf");
        return buf;
    }
    for (precision = 0; precision <= 16; precision += 1) {
        snprintf(work, sizeof work, "%.*e", precision, value);
        if (strtod(work, NULL) == value) {
            break;
        }
    }
    /* `work` reads like `-2.5e+02`: sign, one digit, a point, the rest, exponent. */
    if (work[at] == '-') {
        negative = 1;
        at += 1;
    }
    for (; work[at] != '\\0' && work[at] != 'e' && work[at] != 'E'; at += 1) {
        if (work[at] >= '0' && work[at] <= '9' && count < 23) {
            digits[count++] = work[at];
        }
    }
    if (work[at] != '\\0') {
        exponent = atoi(work + at + 1);
    }
    if (negative) {
        buf[len++] = '-';
    }
    if (exponent < -4 || exponent >= 16) {
        buf[len++] = digits[0];
        if (count > 1) {
            buf[len++] = '.';
            for (index = 1; index < count; index += 1) {
                buf[len++] = digits[index];
            }
        }
        buf[len++] = 'e';
        buf[len++] = exponent < 0 ? '-' : '+';
        if (exponent < 0) {
            exponent = -exponent;
        }
        if (exponent < 10) {
            buf[len++] = '0';
        }
        len += snprintf(buf + len, (size_t)(64 - len), "%d", exponent);
    } else if (exponent >= 0) {
        for (index = 0; index <= exponent; index += 1) {
            buf[len++] = index < count ? digits[index] : '0';
        }
        buf[len++] = '.';
        if (exponent + 1 >= count) {
            buf[len++] = '0';
        } else {
            for (index = exponent + 1; index < count; index += 1) {
                buf[len++] = digits[index];
            }
        }
    } else {
        buf[len++] = '0';
        buf[len++] = '.';
        for (index = 0; index < -exponent - 1; index += 1) {
            buf[len++] = '0';
        }
        for (index = 0; index < count; index += 1) {
            buf[len++] = digits[index];
        }
    }
    buf[len] = '\\0';
    return buf;
}
"""


class C99Lane(Lane):
    """Emit a C translation unit from the shared IR."""

    name = "c99"
    capabilities = CAPABILITIES

    def __init__(self) -> None:
        self.module: irl.Module | None = None
        self.body = Emitter()
        self.out = self.body
        self.protos: list[str] = []
        self.options: dict[str, Ty] = {}
        self.struct_fields: dict[str, dict[str, Ty]] = {}
        self.struct_order: list[str] = []
        self.impls: dict[str, list[irl.IFn]] = {}
        self.enums: dict[str, list[tuple[str, list[Ty] | None]]] = {}
        self.vecs: dict[str, Ty] = {}
        self.results: dict[str, Ty] = {}
        self.ret_ty: Ty | None = None
        self.uses_upper = False
        self.uses_cast_check = False
        self.uses_string_conversion = False
        self.uses_string_concat = False
        self.uses_debug_str = False
        self.uses_sleep_ms = False
        self.uses_drain = False
        self.tasks: dict[str, Ty] = {}
        self.task_sites: list[str] = []
        self.task_seq = 0
        self.temps = 0
        # C has one namespace per function, so a rebound name gets a fresh
        # spelling here instead of a redeclaration.
        self.cnames: dict[str, str] = {}
        self.name_seq = 0
        # Active `defer` statements per lexical scope, innermost last.
        self.defers: list[list[irl.Stmt]] = []
        # defer-stack indices of enclosing loop bodies, for break/continue.
        self.loop_scopes: list[int] = []
        # Function-scope `errdefer` markers, run on Err exits only.
        self.err_defers: list[irl.Stmt] = []

    # -- small utilities -------------------------------------------------

    def fail(self, detail: str, node: object | None = None) -> Exception:
        from compiler.lowering.codegen.base import NotLowered

        return NotLowered(
            self.name,
            type(node).__name__ if node is not None else "construct",
            detail,
            getattr(node, "loc", None),
        )

    @contextlib.contextmanager
    def name_scope(self):
        """A block's rebindings: a `let` inside braces dies with the braces.

        `rebind` hands a re-declared name a fresh spelling so C accepts two
        declarations. Inside a nested block that spelling is local to the block,
        so the mapping has to be undone at its closing brace — otherwise the
        rest of the function keeps reading a name that is no longer declared.
        """
        saved = self.cnames
        self.cnames = dict(saved)
        try:
            yield
        finally:
            self.cnames = saved

    def cname(self, name: str) -> str:
        """The C spelling of a source name under the current rebindings."""
        return self.cnames.get(name, name)

    def rebind(self, name: str) -> str:
        """Bind *name* again, returning a spelling C will accept."""
        if name not in self.cnames:
            self.cnames[name] = name
            return name
        self.name_seq += 1
        fresh = f"{name}__{self.name_seq}"
        self.cnames[name] = fresh
        return fresh

    def temp(self, hint: str = "t") -> str:
        self.temps += 1
        return f"_{hint}{self.temps}"

    def payload_name(self, ty: Ty) -> str:
        if ty.kind in {"vec", "arr"}:
            element = ty.args[0] if ty.args else Ty("unknown")
            return f"vec_{self.payload_name(element)}"
        if ty.kind == "result":
            value = ty.args[0] if ty.args else Ty("unknown")
            return f"res_{self.payload_name(value)}"
        if ty.kind == "struct":
            found = self.variant_of(ty)
            if found is not None:
                return f"Pl_{found[0]}"
            return f"Pl_{ty.name}"
        if ty.kind == "str":
            return "str"
        return ty.kind

    def c_type(self, ty: Ty | None, what: str = "value") -> str:
        if ty is None or ty.kind == "unknown":
            raise self.fail(f"no settled type for {what}")
        if ty.kind == "i64":
            return "long long"
        if ty.kind == "f64":
            return "double"
        if ty.kind == "bool":
            return "bool"
        if ty.kind == "char":
            return "char"
        if ty.kind == "str":
            return "const char *"
        if ty.kind == "unit":
            return "void"
        if ty.kind == "struct":
            found = self.variant_of(ty)
            if found is not None:
                return f"Pl_{found[0]}"
            return f"Pl_{ty.name}"
        if ty.kind == "arr":
            element = ty.args[0] if ty.args else Ty("unknown")
            return self.c_type(Ty("vec", (element,)), "array as Vec")
        if ty.kind == "vec":
            if not ty.args:
                raise self.fail("a Vec with no element type")
            element = ty.args[0]
            if element.kind not in {"i64", "f64", "bool", "char", "str"}:
                raise self.fail(f"Vec<{element.text}> is a hole in this lane")
            name = self.payload_name(element)
            self.vecs[name] = element
            # The vec helpers return Option<element>: that Option type and its
            # helpers must exist even when the program never names one.
            self.options.setdefault(name, element)
            self.c_type(element, "Vec element")
            return f"_PlVec_{name}"
        if ty.kind == "result":
            if len(ty.args) != 2:
                raise self.fail("a Result with no value/error pair")
            value_ty = ty.args[0]
            if value_ty.kind not in {"i64", "f64", "bool", "char", "str"}:
                raise self.fail(f"Result<{value_ty.text}, _> is a hole in this lane")
            name = self.payload_name(value_ty)
            self.results[name] = value_ty
            return f"_PlRes_{name}"
        if ty.kind == "task":
            if not ty.args:
                raise self.fail("a task with no result type")
            payload = ty.args[0]
            if payload.kind == "unknown":
                raise self.fail("no settled type for a task result")
            name = self.payload_name(payload)
            self.tasks[name] = payload
            if payload.kind != "unit":
                self.c_type(payload, "task result")
            return f"_PlTask_{name} *"
        if ty.kind == "opt":
            payload = ty.args[0] if ty.args else Ty("unknown")
            if payload.kind == "opt":
                raise self.fail("Option<Option<T>> has no C spelling here")
            if payload.kind == "unit":
                raise self.fail("Option<()> has no C spelling here")
            name = self.payload_name(payload)
            self.options[name] = payload
            return f"_PlOpt_{name}"
        raise self.fail(f"{ty.text} has no C spelling in this lane")

    # -- entry -----------------------------------------------------------

    def emit(self, module: irl.Module, *, source_name: str = "main.poly") -> str:
        self.module = module
        self.body = Emitter()
        self.out = self.body
        self.protos = []
        self.options = {}
        self.impls = {}
        self.enums = {}
        self.vecs = {}
        self.results = {}
        self.ret_ty = None
        self.struct_fields = {}
        self.struct_order = []
        self.uses_upper = False
        self.uses_cast_check = False
        self.uses_string_conversion = False
        self.uses_string_concat = False
        self.uses_debug_str = False
        self.uses_sleep_ms = False
        self.uses_drain = False
        self.tasks = {}
        self.task_sites = []
        self.task_seq = 0
        self.temps = 0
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
        # C has one namespace per function, so a rebound name gets a fresh
        # spelling here instead of a redeclaration.
        self.cnames: dict[str, str] = {}
        self.name_seq = 0
        self.defers = []
        self.loop_scopes = []
        self.err_defers = []

        for item in items:
            if isinstance(item, irl.IStruct):
                if item.generics:
                    raise self.fail(
                        "a generic struct needs monomorphisation first", item
                    )
                self.struct_order.append(item.name)
                self.struct_fields[item.name] = {
                    name: (ty.ty if ty.ty is not None else Ty("unknown"))
                    for name, ty, _ in item.fields
                }
            elif isinstance(item, irl.IEnum):
                variants = []
                for name, payload in item.variants:
                    variants.append(
                        (
                            name,
                            None
                            if payload is None
                            else [self.enum_payload(entry) for entry in payload],
                        )
                    )
                self.enums[item.name] = variants
            elif isinstance(item, irl.IImpl):
                key = self.impl_key(item.ty.ty, item)
                self.impls.setdefault(key, []).extend(item.methods)

        for item in items:
            if isinstance(item, (irl.IStruct, irl.IEnum)):
                continue  # emitted as a typedef block before the bodies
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
                self.body.line(f"/* unit {item.name}: erased before code generation */")
            elif isinstance(
                item, (irl.ITypeAlias, irl.IUse, irl.IImport, irl.IInclude, irl.ITrait)
            ):
                self.body.line(
                    f"/* {type(item).__name__} {getattr(item, 'name', '')}: no C form */"
                )
            elif isinstance(item, irl.IError):
                raise self.fail(
                    "`exception` needs the raise/catch path this lane omits", item
                )
            else:
                raise self.fail("this item has no C form in this lane", item)

        parts = [
            f"/* Lowered from {source_name} by the shared lowering layer. */",
            _INCLUDES,
            "",
        ]
        structs = self.struct_decls()
        if structs:
            parts.append(structs)
            parts.append("")
        enums = self.enum_decls()
        if enums:
            parts.append(enums)
            parts.append("")
        vec_types = self.vec_typedefs()
        if vec_types:
            parts.append(vec_types)
            parts.append("")
        options = self.option_decls()
        if options:
            parts.append(options)
            parts.append("")
        vectors = self.vec_decls()
        if vectors:
            parts.append(vectors)
            parts.append("")
        results = self.result_decls()
        if results:
            parts.append(results)
            parts.append("")
        parts.append(_F64_HELPER)
        parts.append(_HELPERS if self.uses_upper else "")
        parts.append(_CAST_HELPER if self.uses_cast_check else "")
        parts.append(_CONVERSION_HELPER if self.uses_string_conversion else "")
        parts.append(_SLEEP_HELPER if self.uses_sleep_ms else "")
        parts.append(_CONCAT_HELPER if self.uses_string_concat else "")
        parts.append(_DEBUG_STR_HELPER if self.uses_debug_str else "")
        if self.uses_drain or self.tasks:
            parts.append(_TASK_PENDING_HELPER)
        if self.protos:
            parts.append("")
            parts.extend(f"{proto};" for proto in self.protos)
        tasks = self.task_decls()
        if tasks:
            parts.append("")
            parts.append(tasks)
        parts.append("")
        parts.append(self.body.text().rstrip("\n"))
        parts.append("")
        parts.append(self.entry(module))
        return "\n".join(parts).rstrip("\n") + "\n"

    def struct_decls(self) -> str:
        if not self.struct_order:
            return ""
        out = Emitter()
        for name in self.struct_order:
            out.line(f"typedef struct Pl_{name} Pl_{name};")
        for name in self.struct_order:
            fields = self.struct_fields[name]
            if not fields:
                out.line(f"struct Pl_{name} {{ char _unit; }};")
                continue
            out.line(f"struct Pl_{name} {{")
            with out.indent():
                for field_name, ty in fields.items():
                    if ty.kind == "unit":
                        out.line(f"/* {field_name}: unit has no storage */")
                        continue
                    if ty.kind in {"opt", "vec", "result", "arr"}:
                        raise self.fail(
                            f"struct field {name}.{field_name} of {ty.text} needs a declaration "
                            "this lane emits after the struct",
                            irl.Loc(),
                        )
                    out.line(
                        f"{self.c_type(ty, f'field {name}.{field_name}')} {field_name};"
                    )
            out.line("};")
        return out.text().rstrip("\n")

    def enum_payload(self, ty) -> Ty:
        from compiler.lowering.types import parse_type

        return ty.ty if ty.ty is not None else parse_type(ty.text)

    def enum_decls(self) -> str:
        if not self.enums:
            return ""
        out = Emitter()
        for name, variants in self.enums.items():
            out.line(f"typedef struct Pl_{name} Pl_{name};")
        for name, variants in self.enums.items():
            out.line(f"struct Pl_{name} {{")
            with out.indent():
                out.line("int tag;")
                if any(payload is not None for _, payload in variants):
                    out.line("union {")
                    with out.indent():
                        for variant, payload in variants:
                            if payload is None:
                                continue
                            out.line("struct {")
                            with out.indent():
                                for index, ty in enumerate(payload):
                                    if ty.kind == "unit":
                                        continue
                                    out.line(
                                        f"{self.c_type(ty, f'{name}::{variant}.{index}')} _{index};"
                                    )
                            out.line(f"}} {variant};")
                    out.line("} payload;")
            out.line("};")
        return out.text().rstrip("\n")

    def enum_variant(self, path: str) -> tuple[str, int, str] | None:
        owner, _, variant = path.rpartition("::")
        if not owner:
            return None
        for index, (name, _) in enumerate(self.enums.get(owner, [])):
            if name == variant:
                return owner, index, variant
        return None

    def variant_of(self, ty: Ty | None) -> tuple[str, int, str] | None:
        """``("Shape", 2)`` for a `Shape::Empty`-shaped type, else ``None``."""
        if ty is None or ty.kind != "struct" or "::" not in ty.name:
            return None
        owner, _, variant = ty.name.rpartition("::")
        table = self.enums.get(owner)
        if table is None:
            return None
        for index, (name, _) in enumerate(table):
            if name == variant:
                return owner, index, variant
        return None

    def enum_literal(
        self,
        owner: str,
        index: int,
        variant: str,
        args: list[str],
        payload: list[Ty] | None,
    ) -> str:
        if payload is None or not args:
            return f"(Pl_{owner}){{ .tag = {index} }}"
        items = ", ".join(
            f".payload.{variant}._{position} = {value}"
            for position, value in enumerate(args)
        )
        return f"(Pl_{owner}){{ .tag = {index}, {items} }}"

    def option_decls(self) -> str:
        out = Emitter()
        for name, payload in sorted(self.options.items()):
            storage = self.c_type(payload, f"Option<{payload.text}> payload")
            if storage == "void":
                continue
            out.line(f"typedef struct {{ bool has; {storage} value; }} _PlOpt_{name};")
            out.line(f"static _PlOpt_{name} _pl_opt_{name}_some({storage} value) {{")
            with out.indent():
                out.line(
                    f"_PlOpt_{name} out; out.has = true; out.value = value; return out;"
                )
            out.line("}")
            out.line(f"static _PlOpt_{name} _pl_opt_{name}_none(void) {{")
            with out.indent():
                out.line(
                    f"_PlOpt_{name} out; out.has = false; out.value = {self.zero(payload)}; return out;"
                )
            out.line("}")
            out.line(
                f"static bool _pl_opt_{name}_take(_PlOpt_{name} value, {storage} *out) {{"
            )
            with out.indent():
                out.line("if (!value.has) { return false; }")
                out.line("*out = value.value;")
                out.line("return true;")
            out.line("}")
            out.line(
                f"static {storage} _pl_opt_{name}_unwrap_or(_PlOpt_{name} value, {storage} fallback) {{"
            )
            with out.indent():
                out.line("return value.has ? value.value : fallback;")
            out.line("}")
            out.line(f"static {storage} _pl_opt_{name}_unwrap(_PlOpt_{name} value) {{")
            with out.indent():
                out.line("if (!value.has) {")
                with out.indent():
                    out.line('fprintf(stderr, "unwrap on a None Option\\n");')
                    out.line("exit(1);")
                out.line("}")
                out.line("return value.value;")
            out.line("}")
        return out.text().rstrip("\n")

    def zero(self, ty: Ty) -> str:
        if ty.kind == "str":
            return '""'
        if ty.kind in {"struct", "vec", "arr", "opt", "result"}:
            return f"({self.c_type(ty, 'zero value')}){{0}}"
        return "0"

    def entry(self, module: irl.Module) -> str:
        out = Emitter()
        main = next((fn for fn in module.functions() if fn.name == "main"), None)
        if main is None:
            out.line("int main(void) { return 0; }")
            return out.text().rstrip("\n")
        if main.params:
            raise self.fail("`main` with parameters has no C entry point", main)
        ret = main.ret.ty if main.ret is not None else Ty("unit")
        if ret is None or ret.kind == "unit":
            out.line("int main(void) {")
            with out.indent():
                out.line("pl_main();")
                out.line("return 0;")
            out.line("}")
        else:
            out.line("int main(void) {")
            with out.indent():
                out.line(f"{self.c_type(ret, 'main return')} result = pl_main();")
                out.line(f"printf({c_string(self.conversion(ret) + chr(10))}, result);")
                out.line("return 0;")
            out.line("}")
        return out.text().rstrip("\n")

    # -- functions -------------------------------------------------------

    def task_storage(self, ty: Ty) -> str:
        """C storage for a task result; unit gets a dummy slot."""
        if ty.kind == "unit":
            return "long long"
        return self.c_type(ty, "task result")

    def task_decls(self) -> str:
        blocks: list[str] = []
        for name, payload in sorted(self.tasks.items()):
            storage = self.task_storage(payload)
            zero = "0" if payload.kind == "unit" else self.zero(payload)
            block = [
                f"typedef struct {{ bool done; {storage} value; void *ctx; "
                f"void (*run)(void *, {storage} *); }} _PlTask_{name};",
            ]
            if payload.kind == "unit":
                block.extend(
                    [
                        f"static void _pl_task_{name}_join(_PlTask_{name} *task) {{",
                        "    if (task == NULL) return;",
                        "    if (!task->done) {",
                        "        task->run(task->ctx, &task->value);",
                        "        task->done = true;",
                        "        free(task->ctx);",
                        "        task->ctx = NULL;",
                        "    }",
                        "}",
                        f"static void _pl_task_{name}_join_void(void *raw) {{",
                        f"    _pl_task_{name}_join((_PlTask_{name} *)raw);",
                        "}",
                    ]
                )
            else:
                block.extend(
                    [
                        f"static {storage} _pl_task_{name}_join(_PlTask_{name} *task) {{",
                        f"    if (task == NULL) return {zero};",
                        "    if (!task->done) {",
                        "        task->run(task->ctx, &task->value);",
                        "        task->done = true;",
                        "        free(task->ctx);",
                        "        task->ctx = NULL;",
                        "    }",
                        "    return task->value;",
                        "}",
                        f"static void _pl_task_{name}_join_void(void *raw) {{",
                        f"    (void)_pl_task_{name}_join((_PlTask_{name} *)raw);",
                        "}",
                    ]
                )
            block.extend(
                [
                    f"static _PlTask_{name} *_pl_task_{name}_new(void *ctx, "
                    f"void (*run)(void *, {storage} *)) {{",
                    f"    _PlTask_{name} *task = (_PlTask_{name} *)malloc(sizeof(_PlTask_{name}));",
                    f"    task->done = false; task->value = {zero}; task->ctx = ctx; task->run = run;",
                    f"    _pl_pending_add((void *)task, _pl_task_{name}_join_void);",
                    "    return task;",
                    "}",
                ]
            )
            blocks.append("\n".join(block))
        for site in self.task_sites:
            blocks.append(site)
        return "\n\n".join(blocks)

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

    def enter_function(self, fn: irl.IFn) -> None:
        self.cnames = {}
        self.name_seq = 0
        self.defers = []
        self.loop_scopes = []
        self.err_defers = []
        for pattern in fn.params:
            if isinstance(pattern, irl.PIdent):
                self.cnames[pattern.name] = pattern.name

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
        params = self.params(fn)
        ret_c = self.c_type(ret, "return type")
        self.ret_ty = ret
        proto = f"{ret_c} {name}({params})"
        self.protos.append(proto)
        self.out = self.body
        self.enter_function(fn)
        self.out.line(proto + " {")
        with self.out.indent():
            self.emit_function_body(fn, ret)
        self.out.line("}")
        self.out.blank()

    def emit_function_body(self, fn: irl.IFn, ret: Ty) -> None:
        """Emit the body and run function-scope `defer`/`errdefer` on exits."""
        self.err_defers = [
            stmt for stmt in fn.body.stmts if isinstance(stmt, irl.SErrDefer)
        ]
        self.block_stmts(fn.body, scoped=False, function_body=True)
        defer_lines = self._defer_lines_from(0)
        err_lines = self._errdefer_lines() if ret.kind == "result" else []
        if fn.body.tail is not None:
            if ret.kind == "unit":
                code = self.expr(fn.body.tail)
                if code and code != "0":
                    self.out.line(f"{code};")
                for line in defer_lines:
                    self.out.line(line)
            else:
                tail = self.value(fn.body.tail, ret)
                code = self.wrap_to(fn.ret.ty, tail)
                if err_lines or defer_lines:
                    tmp = self.temp("fd")
                    self.out.line(f"{self.c_type(ret, 'defer return')} {tmp} = {code};")
                    if err_lines:
                        self.out.line(f"if (!{tmp}.ok) {{")
                        with self.out.indent():
                            for line in err_lines:
                                self.out.line(line)
                        self.out.line("}")
                    for line in defer_lines:
                        self.out.line(line)
                    self.out.line(f"return {tmp};")
                else:
                    self.out.line(f"return {code};")
        else:
            for line in defer_lines:
                self.out.line(line)
        if self.defers:
            self.defers.pop()
        self.err_defers = []

    def method(self, fn: irl.IFn, owner: Ty) -> None:
        if fn.body is None:
            raise self.fail("a bodyless method", fn)
        ret = fn.ret.ty if fn.ret is not None else Ty("unit")
        if ret is None:
            ret = Ty("unit")
        params = self.params(fn, owner=owner)
        ret_c = self.c_type(ret, "method return")
        self.ret_ty = ret
        head = f"{ret_c} Pl_{self.impl_key(owner, fn)}_{fn.name}({params})"
        self.protos.append(head)
        self.out = self.body
        self.enter_function(fn)
        self.out.line(head + " {")
        with self.out.indent():
            self.emit_function_body(fn, ret)
        self.out.line("}")
        self.out.blank()

    def params(self, fn: irl.IFn, owner: Ty | None = None) -> str:
        rendered = []
        for param in fn.params:
            if param.name == "self":
                if owner is None:
                    raise self.fail("`self` outside an impl block", fn)
                rendered.append(f"{self.self_type(owner, fn)} self")
                continue
            ty = param.ty.ty if param.ty is not None else None
            rendered.append(
                f"{self.c_type(ty, f'parameter {param.name}')} {param.name}"
            )
        if owner is not None and "self" not in [param.name for param in fn.params]:
            rendered.insert(0, f"{self.self_type(owner, fn)} self")
        if not rendered:
            return "void"
        return ", ".join(rendered)

    def const(self, item: irl.IConst) -> None:
        ty = (
            item.ty.ty
            if item.ty is not None
            else (item.value.ty if item.value is not None else None)
        )
        code = self.expr(item.value) if item.value is not None else "0"
        if "({" in code:
            raise self.fail(
                "a const initialiser that needs a statement expression", item
            )
        keyword = "static " if item.static else ""
        self.body.line(
            f"{keyword}const {self.c_type(ty, 'const type')} {item.name} = {code};"
        )

    # -- statements ------------------------------------------------------

    def _defer_lines_from(self, start: int) -> list[str]:
        """C lines for the active defers from scope *start* outward, LIFO."""
        lines: list[str] = []
        for scope_defers in reversed(self.defers[start:]):
            for stmt in reversed(scope_defers):
                lines.extend(self._defer_body_lines(stmt))
        return lines

    def _errdefer_lines(self) -> list[str]:
        """C lines for the function-scope `errdefer` bodies, LIFO."""
        lines: list[str] = []
        for stmt in reversed(self.err_defers):
            lines.extend(self._defer_body_lines(stmt))
        return lines

    def _defer_body_lines(self, stmt: irl.Stmt) -> list[str]:
        buffer = Emitter()
        previous = self.out
        self.out = buffer
        try:
            body = stmt.body
            if isinstance(body, irl.Block):
                self.block_stmts(body)
            else:
                code = self.expr(body)
                if code and code != "0":
                    self.out.line(f"{code};")
        finally:
            self.out = previous
        return [line.strip() for line in buffer.text().splitlines() if line.strip()]

    def block_stmts(
        self,
        block: irl.Block,
        *,
        scoped: bool = True,
        function_body: bool = False,
        loop_body: bool = False,
    ) -> None:
        saved = self.cnames
        if scoped:
            self.cnames = dict(saved)
        self.defers.append([])
        if loop_body:
            self.loop_scopes.append(len(self.defers) - 1)
        try:
            for stmt in block.stmts:
                self.stmt(stmt)
            if not function_body:
                for line in self._defer_lines_from(len(self.defers) - 1):
                    self.out.line(line)
        finally:
            if loop_body and self.loop_scopes:
                self.loop_scopes.pop()
            if not function_body:
                self.defers.pop()
            if scoped:
                self.cnames = saved

    def stmt(self, stmt: irl.Stmt) -> None:
        if isinstance(stmt, irl.SLet):
            self.stmt_let(stmt)
            return
        if isinstance(stmt, irl.SExpr):
            # A loop used as a statement is a statement, not a value: the
            # statement-expression wrapper would make gcc warn about the
            # condition reading a variable its body writes.
            if isinstance(stmt.expr, (irl.ELoop, irl.EWhile, irl.EWhileLet, irl.EFor)):
                self.stmt_loop(stmt.expr)
                return
            if isinstance(stmt.expr, irl.EIf) and stmt.expr.els is None:
                self.stmt_if(stmt.expr)
                return
            code = self.expr(stmt.expr)
            if code and code != "0":
                self.out.line(f"{code};")
            return
        if isinstance(stmt, irl.SGuardCheck):
            cond = self.expr(stmt.cond)
            self.out.line(f"if (!({cond})) {{")
            with self.out.indent():
                self.block_stmts(stmt.else_block)
            self.out.line("}")
            return
        if isinstance(stmt, irl.SGuardBind):
            ty = stmt.value.ty or Ty("unknown")
            if ty.kind != "opt":
                raise self.fail("guard let over a non-Option value", stmt)
            subject = self.temp("g")
            self.out.line(
                f"{self.c_type(ty, 'guard subject')} {subject} = {self.expr(stmt.value)};"
            )
            payload = ty.args[0] if ty.args else Ty("unknown")
            storage = self.temp("gv")
            self.out.line(f"{self.c_type(payload, 'guard payload')} {storage};")
            self.out.line(f"if (!{self.take_name(ty)}({subject}, &{storage})) {{")
            with self.out.indent():
                self.block_stmts(stmt.else_block)
            self.out.line("}")
            container = (
                subject if isinstance(stmt.pattern, (irl.PEnum, irl.PPath)) else storage
            )
            decls, assigns = self.bind(stmt.pattern, container)
            for line in decls:
                self.out.line(line)
            for line in assigns:
                self.out.line(line)
            return
        if isinstance(stmt, irl.SDefer):
            if not self.defers:
                raise self.fail("a `defer` outside a function", stmt)
            self.defers[-1].append(stmt)
            return
        if isinstance(stmt, irl.SErrDefer):
            # Function-scoped and emitted by `emit_function_body`; a marker a
            # nested block owns is inert, matching the reference lane.
            return
        if isinstance(stmt, irl.SItem):
            raise self.fail("a nested item", stmt)
        raise self.fail("defer/errdefer/catch need the exit path this lane omits", stmt)

    def stmt_let(self, stmt: irl.SLet) -> None:
        if stmt.bang:
            raise self.fail(
                "`let!` needs a scope construct this lane has not lowered", stmt
            )
        if stmt.value is None:
            raise self.fail("a binding without a value", stmt)
        if isinstance(stmt.value, (irl.EFor, irl.EWhile, irl.EWhileLet, irl.ELoop)):
            # The reference types a loop expression as `()`, so this binding has no
            # value to hold; emitting `void x = ({ ... })` produced C that no
            # compiler accepts, and nothing above refused the program first.
            raise self.fail("a loop used as a value", stmt)
        if isinstance(stmt.pattern, irl.PIdent):
            ty = (
                stmt.ty.ty
                if stmt.ty is not None and stmt.ty.ty is not None
                else (stmt.pattern.ty or stmt.value.ty)
            )
            code = self.wrap_to(ty, self.value(stmt.value, ty))
            local = self.rebind(stmt.pattern.name)
            self.out.line(f"{self.c_type(ty, f'local {local}')} {local} = {code};")
            return
        code = self.expr(stmt.value)
        if isinstance(stmt.pattern, irl.PWild):
            return
        subject = self.temp("l")
        self.out.line(
            f"{self.c_type(stmt.value.ty, 'let subject')} {subject} = {code};"
        )
        if stmt.else_block is not None:
            cond = self.test(stmt.pattern, subject)
            self.out.line(f"if (!({cond})) {{")
            with self.out.indent():
                self.block_stmts(stmt.else_block)
            self.out.line("}")
        decls, assigns = self.bind(stmt.pattern, subject)
        for line in decls:
            self.out.line(line)
        for line in assigns:
            self.out.line(line)

    def take_name(self, ty: Ty) -> str:
        payload = ty.args[0] if ty.kind == "opt" and ty.args else Ty("unknown")
        return f"_pl_opt_{self.payload_name(payload)}_take"

    # -- patterns --------------------------------------------------------

    def test(self, pattern: irl.Pat, code: str) -> str:
        if isinstance(pattern, (irl.PWild, irl.PIdent, irl.PBind)):
            return "1"
        if isinstance(pattern, irl.PLit):
            return f"{code} == {self.expr(pattern.value)}"
        if isinstance(pattern, irl.PRange):
            parts = []
            if pattern.start is not None:
                parts.append(f"{code} >= {self.expr(pattern.start)}")
            if pattern.end is not None:
                op = "<=" if pattern.inclusive else "<"
                parts.append(f"{code} {op} {self.expr(pattern.end)}")
            return " && ".join(parts) or "1"
        if isinstance(pattern, irl.POr):
            return " || ".join(f"({self.test(alt, code)})" for alt in pattern.alts)
        if isinstance(pattern, irl.PPath):
            leaf = pattern.path.split("::")[-1]
            if self.enum_variant(pattern.path) is not None:
                return f"{code}.tag == {self.enum_variant(pattern.path)[1]}"
            if leaf == "Some":
                return f"{code}.has"
            if leaf == "None":
                return f"!{code}.has"
            raise self.fail("this path pattern has no C form", pattern)
        if isinstance(pattern, irl.PEnum):
            leaf = pattern.path.split("::")[-1]
            if leaf == "Some":
                return f"{code}.has"
            if leaf == "None":
                return f"!{code}.has"
            found = self.enum_variant(pattern.path)
            if found is not None:
                return f"{code}.tag == {found[1]}"
            raise self.fail("a Result pattern has no C form", pattern)
        raise self.fail("this pattern has no C form", pattern)

    def bind(self, pattern: irl.Pat, code: str) -> tuple[list[str], list[str]]:
        """``(declarations, assignments)``: a C name must exist before it is used."""
        if isinstance(pattern, (irl.PWild, irl.PLit, irl.PRange, irl.PPath)):
            return [], []
        if isinstance(pattern, irl.POr):
            # Only an or-pattern whose alternatives bind the same names could
            # be lowered; this lane refuses that case instead of guessing.
            raise self.fail("an or-pattern that binds names", pattern)
        if isinstance(pattern, irl.PIdent):
            ty = pattern.ty or Ty("unknown")
            return [
                f"{self.c_type(ty, f'binding {pattern.name}')} {pattern.name} = {code};"
            ], []
        if isinstance(pattern, irl.PBind):
            decls, assigns = self.bind(pattern.inner, code)
            ty = pattern.ty or Ty("unknown")
            head = [
                f"{self.c_type(ty, f'binding {pattern.name}')} {pattern.name} = {code};"
            ]
            return head + decls, assigns
        if (
            isinstance(pattern, irl.PEnum)
            and self.enum_variant(pattern.path) is not None
        ):
            owner, _, variant = self.enum_variant(pattern.path)
            payload = dict(self.enums[owner]).get(variant)
            decls: list[str] = []
            for position, sub in enumerate(pattern.args):
                if not isinstance(sub, irl.PIdent):
                    raise self.fail("a nested payload pattern has no C form", pattern)
                fallback = (
                    payload[position]
                    if payload and position < len(payload)
                    else Ty("unknown")
                )
                ty = sub.ty if sub.ty is not None and sub.ty.is_known else fallback
                decls.append(
                    f"{self.c_type(ty, f'binding {sub.name}')} {sub.name} = {code}.payload.{variant}._{position};"
                )
            return decls, []
        if isinstance(pattern, irl.PEnum) and pattern.path.split("::")[-1] == "Some":
            payload = pattern.args[0] if pattern.args else None
            if payload is None:
                return [], []
            if isinstance(payload, irl.PIdent):
                ty = payload.ty or Ty("unknown")
                return [
                    f"{self.c_type(ty, f'binding {payload.name}')} {payload.name} = {code}.value;"
                ], []
            raise self.fail("a nested payload pattern has no C form", pattern)
        raise self.fail("this pattern has no C binding", pattern)

    # -- expressions -----------------------------------------------------

    def expr(self, expr: irl.Expr | None) -> str:
        if expr is None:
            return "0"
        kind = type(expr)
        if kind is irl.EInt:
            return f"{expr.value}LL"
        if kind is irl.EFloat:
            return repr(float(expr.value))
        if kind is irl.EBool:
            return "true" if expr.value else "false"
        if kind is irl.EChar:
            return "'" + str(expr.value).replace("'", "\\'") + "'"
        if kind is irl.EStr:
            return c_string(expr.value)
        if kind is irl.EVar:
            return self.cname(expr.name)
        if kind is irl.EPath:
            found = self.variant_of(expr.ty)
            if found is not None:
                return self.enum_literal(found[0], found[1], found[2], [], None)
            raise self.fail("a path expression that is not an enum variant", expr)
        if kind is irl.ESome:
            ty = expr.ty or Ty("unknown")
            payload = ty.args[0] if ty.kind == "opt" and ty.args else Ty("unknown")
            return f"_pl_opt_{self.payload_name(payload)}_some({self.expr(expr.value)})"
        if kind is irl.ENone:
            ty = expr.ty or Ty("unknown")
            return self.none_for(ty)
        if kind is irl.EBinary:
            return self.expr_binary(expr)
        if kind is irl.EUnary:
            operand = self.expr(expr.operand)
            if expr.op in {"&", "&mut", "*"}:
                return operand
            if expr.op == "!":
                return f"(!{operand})"
            return f"({expr.op}{operand})"
        if kind is irl.EAssign:
            owned = expr.target.ty if isinstance(expr.target, irl.EVar) else None
            return (
                f"{self.expr(expr.target)} = "
                f"{self.wrap_to(owned, self.expr(expr.value))}"
            )
        if kind is irl.ECompoundAssign:
            owned = expr.target.ty if isinstance(expr.target, irl.EVar) else None
            target = self.expr(expr.target)
            value = self.expr(expr.value)
            result = f"{target} {expr.op} {value}"
            return f"{target} = {self.wrap_to(owned, result)}"
        if kind is irl.ECall:
            return self.expr_call(expr)
        if kind is irl.EField:
            return f"{self.wrap(expr.receiver)}.{expr.name}"
        if kind is irl.EMethod:
            return self.expr_method(expr)
        if kind is irl.EOptChain:
            return self.expr_chain(expr)
        if kind is irl.EArray:
            return self.array_value(expr)
        if kind is irl.EIndex:
            receiver_ty = expr.receiver.ty if expr.receiver is not None else None
            code = self.indexable(expr.receiver)
            if receiver_ty is not None and receiver_ty.kind in {"vec", "arr"}:
                name = self.payload_name(
                    receiver_ty.args[0] if receiver_ty.args else Ty("unknown")
                )
                # Normalise negative indexes and check both ends before the
                # raw load; the unchecked form read before the buffer.
                vec = self.wrap(expr.receiver)
                return (
                    f"{code}[_pl_vec_{name}_index("
                    f"{code}, {vec}.len, {self.expr(expr.index)})]"
                )
            return f"{code}[{self.expr(expr.index)}]"
        if kind is irl.EStructInit:
            fields = ", ".join(
                f".{name} = {self.expr(value)}" for name, value in expr.fields
            )
            if expr.rest is None:
                return f"(Pl_{expr.path}){{ {fields} }}"
            # `Struct { ..base, x: 1 }`: copy the base, then override the listed fields.
            tmp = self.temp("si")
            lines = [f"Pl_{expr.path} {tmp} = {self.expr(expr.rest)};"]
            for name, value in expr.fields:
                lines.append(f"{tmp}.{name} = {self.expr(value)};")
            lines.append(f"{tmp};")
            return "({ " + " ".join(lines) + " })"
        if kind is irl.EStructUpdate:
            return self.expr_update(expr)
        if kind is irl.EIf:
            return self.expr_if(expr)
        if kind is irl.EIfLet:
            return self.expr_iflet(expr)
        if kind is irl.EMatch:
            return self.expr_match(expr)
        if kind is irl.EBlock:
            return self.expr_block(expr)
        if kind is irl.ELoop:
            return self.expr_loop(expr)
        if kind is irl.EWhile:
            return self.expr_while(expr)
        if kind is irl.EFor:
            return self.expr_for(expr)
        if kind is irl.EWhileLet:
            return self.expr_while_let(expr)
        if kind is irl.EReturn:
            defer_lines = self._defer_lines_from(0)
            if expr.value is None:
                if defer_lines:
                    return "({ " + " ".join(defer_lines) + " return; })"
                return "return"
            # Render against the declared return type: `return Err(x)` carries no
            # payload type of its own, so without the context it asked for
            # `_pl_res_unknown_err` -- a helper nothing defines, which the C
            # compiler then rejected on the `Result<i64, i64>` function.
            rendered = self.wrap_to(self.ret_ty, self.value(expr.value, self.ret_ty))
            err_lines = (
                self._errdefer_lines()
                if self.ret_ty is not None and self.ret_ty.kind == "result"
                else []
            )
            if err_lines:
                tmp = self.temp("rd")
                parts = [
                    f"{self.c_type(self.ret_ty, 'defer return')} {tmp} = {rendered};",
                    f"if (!{tmp}.ok) {{ " + " ".join(err_lines) + " }",
                    *defer_lines,
                    f"return {tmp};",
                ]
                return "({ " + " ".join(parts) + " })"
            if defer_lines:
                tmp = self.temp("rd")
                return (
                    f"({{ {self.c_type(self.ret_ty, 'defer return')} {tmp} = {rendered}; "
                    + " ".join(defer_lines)
                    + f" return {tmp}; }})"
                )
            return f"return {rendered}"
        if kind is irl.EBreak:
            if expr.label is not None:
                raise self.fail("a labelled break", expr)
            if self.loop_scopes:
                defer_lines = self._defer_lines_from(self.loop_scopes[-1])
                if defer_lines:
                    return "({ " + " ".join(defer_lines) + " break; })"
            return "break"
        if kind is irl.EContinue:
            if expr.label is not None:
                raise self.fail("a labelled continue", expr)
            if self.loop_scopes:
                defer_lines = self._defer_lines_from(self.loop_scopes[-1])
                if defer_lines:
                    return "({ " + " ".join(defer_lines) + " continue; })"
            return "continue"
        if kind is irl.EMacro:
            return self.expr_macro(expr)
        if kind is irl.ECast:
            target = expr.target.ty
            inner = self.expr(expr.expr)
            if target is not None and expr.target.text == "usize":
                self.uses_cast_check = True
                return f"_pl_cast_usize({inner})"
            cast = f"(({self.c_type(target, 'cast')}){inner})"
            factor = cast_factor(
                self.units, self.unit_of(expr.expr), target.unit if target else None
            )
            if factor == 1.0:
                return cast
            return f"((double)({cast} * {factor!r}))"
        if kind is irl.ERaise:
            raise self.fail("`raise` needs the catch path this lane omits", expr)
        if kind is irl.EOk:
            ty = expr.ty
            name = self.payload_name(
                ty.args[0] if ty is not None and ty.args else Ty("unknown")
            )
            return f"_pl_res_{name}_ok({self.expr(expr.value)})"
        if kind is irl.EErr:
            ty = expr.ty
            name = self.payload_name(
                ty.args[0] if ty is not None and ty.args else Ty("unknown")
            )
            return f"_pl_res_{name}_err({self.expr(expr.value)})"
        if kind is irl.ETryOp:
            return self.expr_try(expr)
        if kind in (irl.EYield, irl.EYieldFrom):
            raise self.fail(
                "a generator needs a suspended frame, which this lane does not model",
                expr,
            )
        if kind is irl.EAwait:
            inner_ty = expr.expr.ty if expr.expr is not None else None
            if inner_ty is not None and inner_ty.kind == "task" and inner_ty.args:
                payload = inner_ty.args[0]
                suffix = self.payload_name(payload)
                self.tasks[suffix] = payload
                return f"_pl_task_{suffix}_join({self.expr(expr.expr)})"
            # In this lane's synchronous subset an await just evaluates the
            # inner future, which has already run to completion.
            return self.expr(expr.expr)
        raise self.fail("this expression has no C form in this lane", expr)

    def array_value(self, expr: irl.EArray) -> str:
        if not expr.elems:
            raise self.fail("an empty array literal has no C form", expr)
        element = expr.elems[0].ty
        storage = self.c_type(element, "array element")
        items = ", ".join(self.value(item, element) for item in expr.elems)
        suffix = self.payload_name(element)
        self.c_type(Ty("vec", (element,)), "Vec")
        return f"_pl_vec_{suffix}_from(({storage}[]){{ {items} }}, {len(expr.elems)})"

    def indexable(self, expr: irl.Expr | None) -> str:
        code = self.wrap(expr)
        ty = expr.ty if expr is not None else None
        if ty is not None and ty.kind in {"vec", "arr"}:
            return f"{code}.data"
        return code

    def value(self, expr: irl.Expr | None, ty: Ty | None = None) -> str:
        """Render *expr* at a position whose type is already known.

        A `None` against a known `Option<T>` becomes a zero compound literal
        (the payload was only unknown on its own, not in its context), and
        `Some(x)`/`Variant(x)` reuse the context type instead of re-deriving it.
        """
        if ty is not None and expr is not None:
            if ty.kind == "opt" and isinstance(expr, irl.ENone):
                return f"(({self.c_type(ty, 'None context')}){{0}})"
            if ty.kind == "opt" and isinstance(expr, irl.ESome):
                return self.some_for(ty, self.expr(expr.value))
            if ty.kind == "result" and isinstance(expr, irl.EErr):
                suffix = self.payload_name(ty.args[0])
                self.c_type(ty, "Result")
                return f"_pl_res_{suffix}_err({self.expr(expr.value)})"
            if ty.kind == "result" and isinstance(expr, irl.EOk):
                suffix = self.payload_name(ty.args[0])
                self.c_type(ty, "Result")
                return f"_pl_res_{suffix}_ok({self.expr(expr.value)})"
            found = self.variant_of(ty)
            if found is not None and isinstance(expr, irl.EPath):
                return self.enum_literal(found[0], found[1], found[2], [], None)
        return self.expr(expr)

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
                irl.ECompoundAssign,
            ),
        ):
            return f"({code})"
        return code

    def expr_binary(self, expr: irl.EBinary) -> str:
        return self.wrapped(expr, self.binary_code(expr))

    def wrapped(self, expr: irl.Expr, code: str) -> str:
        """Narrow the result to the width the source declared.

        The lane stores every integer in `long long`, so an `i8` sum is only
        correct once it goes back through `int8_t`, which is what a machine
        does with the same expression.
        """
        return self.wrap_to(expr.ty, code)

    def wrap_to(self, ty: Ty | None, code: str) -> str:
        """Narrow a value at the width `ty` declares, if it declares one.

        A narrow type owns its value on every path in — the binding, an
        assignment and a `return` — so `let a: i8 = 200` is -56 on every lane.
        """
        if ty is None or not ty.wraps:
            return code
        spelling = "int" if ty.signed else "uint"
        return f"((long long)(({spelling}{ty.bits}_t)({code})))"

    def binary_code(self, expr: irl.EBinary) -> str:
        left = self.expr(expr.left)
        right = self.expr(expr.right)
        op = expr.op
        if op == "&&":
            return f"({left} && {right})"
        if op == "||":
            return f"({left} || {right})"
        left_ty = expr.left.ty or Ty("unknown")
        if op in {"==", "!="} and left_ty.kind == "str":
            # `==` on strings is value equality, not pointer identity.
            same = f"(strcmp({left}, {right}) == 0)"
            return same if op == "==" else f"(!{same})"
        if op == "+" and left_ty.kind == "str" and (expr.right.ty or Ty("unknown")).kind == "str":
            self.uses_string_concat = True
            return f"_pl_str_concat({left}, {right})"
        return f"({left} {op} {right})"

    def expr_call(self, expr: irl.ECall) -> str:
        found = self.variant_of(expr.ty)
        if found is not None:
            owner, index, variant = found
            table = dict(self.enums[owner])
            return self.enum_literal(
                owner,
                index,
                variant,
                [self.expr(arg) for arg in expr.args],
                table.get(variant),
            )
        name = ""
        if isinstance(expr.callee, irl.EVar):
            name = expr.callee.name
        elif isinstance(expr.callee, irl.EPath):
            name = "::".join(expr.callee.segments)
        if name in {"print", "println"}:
            return self.printf(expr.args, newline=True)
        if name in {"int", "float"} and len(expr.args) == 1:
            # `int(x)` and `float(x)` are conversions, not calls: the reference
            # runtime spells them as a Python builtin, the C spelling is a cast.
            # A string argument needs a parse the lane does not carry yet, so it
            # is refused rather than emitted as a cast C cannot compile.
            target = "long long" if name == "int" else "double"
            arg = expr.args[0]
            if arg.ty is not None and arg.ty.kind == "str":
                # A string is parsed, not cast: `strtoll` / `strtod` behind a
                # helper that repeats the reference's own refusal sentence.
                self.uses_string_conversion = True
                helper = "_pl_int_of_str" if name == "int" else "_pl_float_of_str"
                return f"{helper}({self.expr(arg)})"
            return f"(({target})({self.expr(arg)}))"
        if name == "block_on":
            if len(expr.args) != 1:
                raise self.fail("`block_on` takes one future", expr)
            self.uses_drain = True
            ty = expr.ty if (expr.ty is not None and expr.ty.is_known) else None
            if ty is None:
                ty = expr.args[0].ty
            if ty is None or not ty.is_known:
                raise self.fail("`block_on` result type was not settled", expr)
            inner = self.expr(expr.args[0])
            if ty.kind == "unit":
                return f"({{ {inner}; _pl_drain(); }})"
            temp = self.temp("b")
            return (
                f"({{ {self.c_type(ty, 'block_on value')} {temp} = {inner}; "
                f"_pl_drain(); {temp}; }})"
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
            payload = ty.args[0] if (ty is not None and ty.args) else Ty("unknown")
            name_suffix = self.payload_name(payload)
            return f"_pl_res_{name_suffix}_ok({self.expr(expr.args[1])})"
        if name == "spawn":
            return self.spawn_handle(expr)
        callee = "pl_main" if name == "main" else self.expr(expr.callee)
        # The argument types were settled by the shared pass, so a bare `None`
        # knows which Option it belongs to at the call site.
        args = ", ".join(self.value(arg, arg.ty) for arg in expr.args)
        return f"{callee}({args})"

    def spawn_handle(self, expr: irl.ECall) -> str:
        """A lazy task handle. The child runs on its first await or drain."""
        self.uses_drain = True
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
        suffix = self.payload_name(payload)
        self.tasks[suffix] = payload
        storage = self.task_storage(payload)
        self.task_seq += 1
        seq = self.task_seq
        fields: list[tuple[str, str, str]] = []
        for index, arg in enumerate(future.args):
            arg_ty = arg.ty or Ty("unknown")
            fields.append(
                (f"_{index}", self.task_storage(arg_ty), self.value(arg, arg_ty))
            )
        if fields:
            ctx_def = (
                f"typedef struct {{ "
                + " ".join(f"{storage_name} {field};" for field, storage_name, _ in fields)
                + f" }} _PlTaskCtx_{seq};"
            )
        else:
            ctx_def = f"typedef struct {{ char _unit; }} _PlTaskCtx_{seq};"
        call_args = ", ".join(f"ctx->_{index}" for index in range(len(future.args)))
        if payload.kind == "unit":
            body = f"    (void){func}({call_args});\n    *out = 0;"
        else:
            body = f"    *out = {func}({call_args});"
        runner_def = (
            f"static void _PlTaskRun_{seq}(void *raw, {storage} *out) {{\n"
            f"    _PlTaskCtx_{seq} *ctx = (_PlTaskCtx_{seq} *)raw;\n"
            f"{body}\n"
            "}"
        )
        self.task_sites.append(ctx_def + "\n" + runner_def)
        lines = [
            f"_PlTaskCtx_{seq} *_pl_ctx = (_PlTaskCtx_{seq} *)malloc(sizeof(_PlTaskCtx_{seq}));"
        ]
        for field, _, code in fields:
            lines.append(f"_pl_ctx->{field} = {code};")
        lines.append(
            f"_PlTask_{suffix} *_pl_task = _pl_task_{suffix}_new((void *)_pl_ctx, _PlTaskRun_{seq});"
        )
        lines.append("_pl_task;")
        return "({ " + " ".join(lines) + " })"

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
            suffix = self.payload_name(payload)
            self.tasks[suffix] = payload
            if payload.kind != "unit":
                self.c_type(payload, "select future value")
            future_code = f"_pl_task_{suffix}_join({future_code})"
        arm_temp = self.temp("arm")
        if payload.kind == "unit":
            future_stmt = f"long long {arm_temp} = 0; {future_code};"
        else:
            storage = self.c_type(payload, "select future value")
            future_stmt = f"{storage} {arm_temp} = {future_code};"
        with self.name_scope():
            self.cnames[binding] = arm_temp
            if result_ty.kind == "unit":
                handler_code = self.expr(handler)
                return f"({{ {future_stmt} {handler_code}; }})"
            result_temp = self.temp("sel")
            handler_code = self.value(handler, result_ty)
            result_storage = self.c_type(result_ty, "select result")
            return (
                f"({{ {future_stmt} {result_storage} {result_temp} = "
                f"{handler_code}; {result_temp}; }})"
            )

    def expr_method(self, expr: irl.EMethod) -> str:
        recv = self.wrap(expr.receiver)
        ty = expr.receiver.ty or Ty("unknown")
        args = [self.expr(arg) for arg in expr.args]
        name = expr.method
        if ty.kind in {"vec", "arr"}:
            return self.vec_method(expr, ty, recv, name, args)
        if ty.kind == "opt":
            payload = ty.args[0] if ty.args else Ty("unknown")
            suffix = self.payload_name(payload)
            if name == "unwrap_or":
                return f"_pl_opt_{suffix}_unwrap_or({recv}, {args[0]})"
            if name in {"unwrap", "expect"}:
                return f"_pl_opt_{suffix}_unwrap({recv})"
            if name == "is_some":
                return f"({recv}.has)"
            if name == "is_none":
                return f"(!{recv}.has)"
            raise self.fail(f"`{name}` on {ty.text} has no C form", expr)
        if ty.kind == "result":
            value_ty = ty.args[0] if ty.args else Ty("unknown")
            suffix = self.payload_name(value_ty)
            self.c_type(ty, "Result")
            if name == "unwrap":
                return f"_pl_res_{suffix}_unwrap({recv})"
            if name == "unwrap_or":
                return f"_pl_res_{suffix}_unwrap_or({recv}, {args[0]})"
            if name == "is_ok":
                return f"_pl_res_{suffix}_is_ok({recv})"
            if name == "is_err":
                return f"_pl_res_{suffix}_is_err({recv})"
            if name == "ok":
                self.c_type(opt(value_ty), "Option")
                return f"_pl_opt_{suffix}_some({recv}.value)"
            raise self.fail(f"`{name}` on {ty.text} has no C form", expr)
        if ty.kind == "str":
            if name == "len":
                return f"((long long)strlen({recv}))"
            if name == "to_upper":
                self.uses_upper = True
                return f"_pl_upper({recv})"
            if name in {"trim", "clone", "to_owned", "to_string"}:
                return recv
            if name == "contains":
                return f"(strstr({recv}, {args[0]}) != NULL)"
            if name == "starts_with":
                return f"(strncmp({recv}, {args[0]}, strlen({args[0]})) == 0)"
            if name == "ends_with":
                return (
                    f"(strlen({recv}) >= strlen({args[0]}) && "
                    f"strcmp({recv} + strlen({recv}) - strlen({args[0]}), {args[0]}) == 0)"
                )
            raise self.fail(f"`{name}` on str has no C form", expr)
        found = self.variant_of(ty)
        if found is not None:
            # An enum value's type is spelled `Colour::Red`, but the method is
            # emitted once per owner (`Pl_Colour_name`), not per variant.
            joined = ", ".join([recv] + args)
            return f"Pl_{found[0]}_{name}({joined})"
        for owner, methods in self.impls.items():
            if name in [method.name for method in methods] and owner == ty.text:
                joined = ", ".join([recv] + args)
                return f"Pl_{owner}_{name}({joined})"
        raise self.fail(f"`{name}` on {ty.text} has no C form", expr)

    def expr_try(self, expr: irl.ETryOp) -> str:
        """`expr?` inside a function whose declared return is a Result or Option.

        `return` inside a GNU statement expression leaves the enclosing
        function, which is exactly the propagation `?` asks for.
        """
        inner = expr.expr.ty
        if inner is None or inner.kind not in {"result", "opt"}:
            raise self.fail("`?` on a value that is not a Result or Option", expr)
        if inner.kind == "result":
            suffix = self.payload_name(inner.args[0])
            storage = "Result"
            ok_field = "ok"
            err_field = "error"
            value_field = "value"
        else:
            suffix = self.payload_name(inner.args[0] if inner.args else Ty("unknown"))
            storage = "Option"
            ok_field = "has"
            err_field = None
            value_field = "value"
        self.c_type(inner, storage)
        ret = self.ret_ty
        if ret is None:
            raise self.fail("`?` outside a function", expr)
        if ret.kind != inner.kind:
            raise self.fail(
                "`?` in a function whose return is not a " + inner.kind.capitalize(),
                expr,
            )
        carried = self.temp("q")
        defer_lines = self._defer_lines_from(0)
        defer_prefix = (" ".join(defer_lines) + " ") if defer_lines else ""
        if inner.kind == "result":
            err_lines = self._errdefer_lines()
            err_prefix = (" ".join(err_lines) + " ") if err_lines else ""
            cond = f"!{carried}.{ok_field}"
            early = (
                f"{err_prefix}{defer_prefix}return _pl_res_{suffix}_err({carried}.{err_field});"
            )
        else:
            cond = f"!{carried}.{ok_field}"
            early = f"{defer_prefix}return _pl_opt_{suffix}_none();"
        return (
            "({ "
            f"{self.c_type(inner, storage)} {carried} = {self.expr(expr.expr)}; "
            f"if ({cond}) {{ {early} }} "
            f"{carried}.{value_field}; "
            "})"
        )

    def none_for(self, ty: Ty) -> str:
        payload = ty.args[0] if ty.kind == "opt" and ty.args else Ty("unknown")
        return f"_pl_opt_{self.payload_name(payload)}_none()"

    def some_for(self, ty: Ty, code: str) -> str:
        payload = ty.args[0] if ty.kind == "opt" and ty.args else Ty("unknown")
        return f"_pl_opt_{self.payload_name(payload)}_some({code})"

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

    def expr_chain(self, expr: irl.EOptChain) -> str:
        result_ty = opt(self.chain_result_type(expr))
        settled = expr.ty
        if (
            settled is not None
            and settled.kind == "opt"
            and settled.args
            and settled.args[0].is_known
        ):
            result_ty = settled
        if result_ty.args and not result_ty.args[0].is_known:
            raise self.fail(
                "a chain whose payload type the shared pass did not settle", expr
            )
        carry = self.temp("c")
        lines = [
            f"{self.c_type(result_ty, 'chain result')} {carry} = {self.none_for(result_ty)};"
        ]
        self.chain_body(
            lines,
            self.expr(expr.base),
            expr.base.ty or Ty("unknown"),
            list(expr.steps),
            result_ty,
            carry,
            0,
        )
        lines.append(f"{carry};")
        return "({ " + " ".join(lines) + " })"

    def chain_body(
        self,
        lines: list[str],
        base: str,
        base_ty: Ty,
        steps: list,
        result_ty: Ty,
        carry: str,
        depth: int,
    ) -> None:
        if base_ty.kind != "opt":
            raise self.fail("a `?.` whose base is not an Option")
        payload = base_ty.args[0] if base_ty.args else Ty("unknown")
        if not steps:
            lines.append(f"{carry} = {base};")
            return
        step, argument = steps[0]
        remaining = steps[1:]
        storage = self.temp(f"s{depth}")
        lines.append(f"{self.c_type(payload, 'chain step')} {storage};")
        lines.append(f"if ({self.take_name(base_ty)}({base}, &{storage})) {{")
        if step == "field":
            next_ty = self.field_type(payload, argument)
            if remaining:
                self.chain_body(
                    lines,
                    f"{storage}.{argument}",
                    next_ty,
                    remaining,
                    result_ty,
                    carry,
                    depth + 1,
                )
            elif next_ty.kind == "opt":
                lines.append(f"{carry} = {storage}.{argument};")
            else:
                lines.append(
                    f"{carry} = {self.some_for(result_ty, f'{storage}.{argument}')};"
                )
            lines.append("}")
            return
        if step == "call":
            method, args = argument
            rendered = ", ".join(self.expr(arg) for arg in args)
            call = f"Pl_{payload.name}_{method}({storage}{', ' if rendered else ''}{rendered})"
            next_ty = self.method_type(payload, method)
            if remaining:
                self.chain_body(
                    lines, call, next_ty, remaining, result_ty, carry, depth + 1
                )
                lines.append("}")
                return
            if next_ty.kind == "opt":
                lines.append(f"{carry} = {call};")
            else:
                lines.append(f"{carry} = {self.some_for(result_ty, call)};")
            lines.append("}")
            return
        if step == "index":
            element = (
                payload.args[0]
                if payload.kind in {"arr", "vec"} and payload.args
                else Ty("unknown")
            )
            next_ty = element
            at = self.temp("i")
            lines.append(f"long long {at} = {self.expr(argument)};")
            # The Python lane answers None for a miss; reading past the buffer
            # would answer whatever the heap happens to hold.
            lines.append(f"if ({at} >= 0 && {at} < {storage}.len) {{")
            rendered = f"{storage}.data[{at}]"
            if remaining:
                self.chain_body(
                    lines,
                    rendered,
                    Ty("arr", (next_ty,)),
                    remaining,
                    result_ty,
                    carry,
                    depth + 1,
                )
            elif result_ty.kind == "opt":
                lines.append(f"{carry} = {self.some_for(result_ty, rendered)};")
            lines.append("}")
            lines.append("}")
            return
        raise self.fail("a chain index step has no C form")

    def field_type(self, ty: Ty, name: str) -> Ty:
        if ty.kind != "struct":
            raise self.fail(f"a field step on {ty.text}")
        fields = self.struct_fields.get(ty.name, {})
        if name not in fields:
            raise self.fail(f"`{name}` is not a field on {ty.name}")
        return fields[name]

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
        """The C type of `self`: the struct typedef, or the scalar itself."""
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

    def expr_update(self, expr: irl.EStructUpdate) -> str:
        base = self.expr(expr.base)
        ty = expr.base.ty or Ty("unknown")
        tmp = self.temp("w")
        lines = [f"{self.c_type(ty, 'with base')} {tmp} = {base};"]
        for name, value in expr.fields:
            lines.append(f"{tmp}.{name} = {self.expr(value)};")
        lines.append(f"{tmp};")
        return "({ " + " ".join(lines) + " })"

    def expr_if(self, expr: irl.EIf) -> str:
        ty = expr.ty or Ty("unknown")
        tmp = self.temp("i")
        cond = self.expr(expr.cond)
        lines = ["({"]
        if ty.kind == "unit":
            lines.append(f"if ({cond}) {{")
            self.block_to_lines(expr.then, lines)
            if expr.els is not None:
                lines.append("} else {")
                if isinstance(expr.els, irl.Block):
                    self.block_to_lines(expr.els, lines)
                else:
                    code = self.expr(expr.els)
                    if code and code != "0":
                        lines.append(f"{code};")
            lines.append("}")
            lines.append("})")
            return " ".join(lines)
        lines.append(f"{self.c_type(ty, 'if result')} {tmp};")
        lines.append(f"if ({cond}) {{")
        self.branch_value(expr.then, tmp, lines, ty)
        if expr.els is not None:
            lines.append("} else {")
            if isinstance(expr.els, irl.Block):
                self.branch_value(expr.els, tmp, lines, ty)
            else:
                lines.append(f"{tmp} = {self.value(expr.els, ty)};")
        lines.append("}")
        lines.append(f"{tmp};")
        lines.append("})")
        return " ".join(lines)

    def block_to_lines(
        self, block: irl.Block, lines: list[str], *, loop_body: bool = False
    ) -> None:
        with self.name_scope():
            self.defers.append([])
            if loop_body:
                self.loop_scopes.append(len(self.defers) - 1)
            try:
                for stmt in block.stmts:
                    self.sub_stmt(stmt, lines)
                for line in self._defer_lines_from(len(self.defers) - 1):
                    lines.append(line)
                if block.tail is not None:
                    code = self.expr(block.tail)
                    if code and code != "0":
                        lines.append(f"{code};")
            finally:
                if loop_body and self.loop_scopes:
                    self.loop_scopes.pop()
                self.defers.pop()

    def branch_value(
        self, block: irl.Block, tmp: str, lines: list[str], ty: Ty | None = None
    ) -> None:
        with self.name_scope():
            self.defers.append([])
            try:
                for stmt in block.stmts:
                    self.sub_stmt(stmt, lines)
                for line in self._defer_lines_from(len(self.defers) - 1):
                    lines.append(line)
                if block.tail is not None:
                    lines.append(f"{tmp} = {self.value(block.tail, ty)};")
            finally:
                self.defers.pop()

    def sub_stmt(self, stmt: irl.Stmt, lines: list[str]) -> None:
        buffer = Emitter()
        previous = self.out
        self.out = buffer
        try:
            self.stmt(stmt)
        finally:
            self.out = previous
        text = buffer.text()
        for line in text.splitlines():
            if line.strip():
                lines.append(line.strip())

    def expr_iflet(self, expr: irl.EIfLet) -> str:
        ty = expr.ty or Ty("unknown")
        tmp = self.temp("il")
        subject = self.temp("ils")
        lines = ["({"]
        value = self.expr(expr.value)
        lines.append(
            f"{self.c_type(expr.value.ty, 'if let subject')} {subject} = {value};"
        )
        if ty.kind != "unit":
            lines.append(f"{self.c_type(ty, 'if let result')} {tmp};")
        cond = self.test(expr.pattern, subject)
        lines.append(f"if ({cond}) {{")
        decls, assigns = self.bind(expr.pattern, subject)
        lines.extend(decls)
        lines.extend(assigns)
        self.branch_value(expr.then, tmp, lines, ty)
        if expr.els is not None:
            lines.append("} else {")
            if isinstance(expr.els, irl.Block):
                self.branch_value(expr.els, tmp, lines, ty)
            else:
                lines.append(f"{tmp} = {self.value(expr.els, ty)};")
        lines.append("}")
        if ty.kind != "unit":
            lines.append(f"{tmp};")
        lines.append("})")
        return " ".join(lines)

    def expr_match(self, expr: irl.EMatch) -> str:
        ty = expr.ty or Ty("unknown")
        tmp = self.temp("m")
        subject = self.temp("ms")
        lines = ["({"]
        lines.append(
            f"{self.c_type(expr.scrutinee.ty, 'match subject')} {subject} = {self.expr(expr.scrutinee)};"
        )
        if ty.kind != "unit":
            lines.append(f"{self.c_type(ty, 'match result')} {tmp} = {self.zero(ty)};")
        # A guard may read a name the pattern binds, so the bindings have to
        # exist before the guard is evaluated. C has no assignment expression
        # that also declares, so each arm binds first inside its own block and
        # the guard becomes a nested test; a failed guard falls through to the
        # next arm through the shared `_pg_matched` flag.
        lines.append("int _pg_matched = 0;")
        for index, arm in enumerate(expr.arms):
            cond = self.test(arm.pattern, subject)
            if index == 0:
                lines.append(f"if ({cond}) {{")
            else:
                lines.append(f"if (!_pg_matched && ({cond})) {{")
            decls, assigns = self.bind(arm.pattern, subject)
            lines.extend(decls)
            lines.extend(assigns)
            if arm.guard is not None:
                guard = self.expr(arm.guard)
                lines.append(f"if ({guard}) {{")
            body = arm.body
            if isinstance(body, irl.EBlock):
                if ty.kind == "unit":
                    self.block_to_lines(body.body, lines)
                else:
                    self.branch_value(body.body, tmp, lines, ty)
            elif ty.kind == "unit":
                code = self.expr(body)
                if code and code != "0":
                    lines.append(f"{code};")
            else:
                lines.append(f"{tmp} = {self.value(body, ty)};")
            lines.append("_pg_matched = 1;")
            if arm.guard is not None:
                lines.append("}")
            lines.append("}")
        if not expr.arms:
            lines.append("")
        if ty.kind != "unit":
            lines.append(f"{tmp};")
        lines.append("})")
        return " ".join(lines)

    def expr_block(self, expr: irl.EBlock) -> str:
        ty = expr.ty or Ty("unknown")
        tmp = self.temp("b")
        lines = ["({"]
        if ty.kind != "unit":
            lines.append(f"{self.c_type(ty, 'block result')} {tmp};")
        with self.name_scope():
            self.defers.append([])
            try:
                for stmt in expr.body.stmts:
                    self.sub_stmt(stmt, lines)
                for line in self._defer_lines_from(len(self.defers) - 1):
                    lines.append(line)
                if expr.body.tail is not None:
                    code = self.expr(expr.body.tail)
                    if ty.kind == "unit":
                        if code and code != "0":
                            lines.append(f"{code};")
                    else:
                        lines.append(f"{tmp} = {code};")
            finally:
                self.defers.pop()
        if ty.kind != "unit":
            lines.append(f"{tmp};")
        lines.append("})")
        return " ".join(lines)

    def stmt_if(self, expr: irl.EIf) -> None:
        """An `if` whose value nobody keeps is a plain branch, not a temp dance."""
        self.out.line(f"if ({self.expr(expr.cond)}) {{")
        with self.out.indent():
            self.block_stmts(expr.then)
        self.out.line("}")
        if expr.els is not None:
            self.out.line("else {")
            with self.out.indent():
                self.block_stmts(expr.els)
            self.out.line("}")

    def stmt_loop(self, expr: irl.Expr) -> None:
        """Emit a loop in statement position, indented, with no value wrapper."""
        if isinstance(expr, irl.ELoop):
            if expr.label is not None:
                raise self.fail("a labelled loop", expr)
            self.out.line("while (1) {")
            with self.out.indent():
                self.block_stmts(expr.body, loop_body=True)
            self.out.line("}")
            return
        if isinstance(expr, irl.EWhile):
            if expr.label is not None:
                raise self.fail("a labelled loop", expr)
            self.out.line(f"while ({self.expr(expr.cond)}) {{")
            with self.out.indent():
                self.block_stmts(expr.body, loop_body=True)
            self.out.line("}")
            return
        if isinstance(expr, irl.EFor):
            if expr.label is not None:
                raise self.fail("a labelled loop", expr)
            if not isinstance(expr.pattern, irl.PIdent):
                raise self.fail("a refutable for-pattern", expr)
            if not isinstance(expr.iter, irl.ERange) or expr.iter.end is None:
                raise self.fail("for over a non-range iterable", expr)
            start = self.expr(expr.iter.start) if expr.iter.start is not None else "0"
            op = "<=" if expr.iter.inclusive else "<"
            var = expr.pattern.name
            self.out.line(
                f"for (long long {var} = {start}; {var} {op} {self.expr(expr.iter.end)}; {var} += 1) {{"
            )
            with self.out.indent():
                self.block_stmts(expr.body, loop_body=True)
            self.out.line("}")
            return
        if isinstance(expr, irl.EWhileLet):
            if expr.label is not None:
                raise self.fail("a labelled loop", expr)
            ty = expr.value.ty or Ty("unknown")
            if ty.kind != "opt":
                raise self.fail("while let over a non-Option value", expr)
            payload = ty.args[0] if ty.args else Ty("unknown")
            subject = self.temp("wl")
            storage = self.temp("wlv")
            self.out.line("while (1) {")
            with self.out.indent():
                self.out.line(
                    f"{self.c_type(ty, 'while let subject')} {subject} = {self.expr(expr.value)};"
                )
                self.out.line(f"{self.c_type(payload, 'while let payload')} {storage};")
                self.out.line(
                    f"if (!{self.take_name(ty)}({subject}, &{storage})) {{ break; }}"
                )
                container = (
                    subject
                    if isinstance(expr.pattern, (irl.PEnum, irl.PPath))
                    else storage
                )
                decls, assigns = self.bind(expr.pattern, container)
                for line in decls:
                    self.out.line(line)
                for line in assigns:
                    self.out.line(line)
                if expr.guard is not None:
                    self.out.line(f"if (!({self.expr(expr.guard)})) {{ break; }}")
                self.block_stmts(expr.body, loop_body=True)
            self.out.line("}")
            return
        raise self.fail("not a loop", expr)

    def expr_loop(self, expr: irl.ELoop) -> str:
        if expr.label is not None:
            raise self.fail("a labelled loop", expr)
        lines = ["({", "while (1) {"]
        self.block_to_lines(expr.body, lines, loop_body=True)
        lines.append("}")
        lines.append("})")
        return " ".join(lines)

    def expr_while(self, expr: irl.EWhile) -> str:
        if expr.label is not None:
            raise self.fail("a labelled loop", expr)
        cond = self.expr(expr.cond)
        lines = ["({", f"while ({cond}) {{"]
        self.block_to_lines(expr.body, lines, loop_body=True)
        lines.append("}")
        lines.append("})")
        return " ".join(lines)

    def expr_while_let(self, expr: irl.EWhileLet) -> str:
        if expr.label is not None:
            raise self.fail("a labelled loop", expr)
        ty = expr.value.ty or Ty("unknown")
        if ty.kind != "opt":
            raise self.fail("while let over a non-Option value", expr)
        payload = ty.args[0] if ty.args else Ty("unknown")
        subject = self.temp("wl")
        storage = self.temp("wlv")
        lines = ["({", "while (1) {"]
        lines.append(
            f"{self.c_type(ty, 'while let subject')} {subject} = {self.expr(expr.value)};"
        )
        lines.append(f"{self.c_type(payload, 'while let payload')} {storage};")
        lines.append(f"if (!{self.take_name(ty)}({subject}, &{storage})) {{ break; }}")
        container = (
            subject if isinstance(expr.pattern, (irl.PEnum, irl.PPath)) else storage
        )
        decls, assigns = self.bind(expr.pattern, container)
        lines.extend(decls)
        lines.extend(assigns)
        if expr.guard is not None:
            lines.append(f"if (!({self.expr(expr.guard)})) {{ break; }}")
        self.block_to_lines(expr.body, lines, loop_body=True)
        lines.append("}")
        lines.append("})")
        return " ".join(lines)

    def expr_for(self, expr: irl.EFor) -> str:
        if expr.label is not None:
            raise self.fail("a labelled loop", expr)
        if not isinstance(expr.pattern, irl.PIdent):
            raise self.fail("a refutable for-pattern", expr)
        iterable = expr.iter
        if not isinstance(iterable, irl.ERange):
            raise self.fail("for over a non-range iterable", expr)
        start = self.expr(iterable.start) if iterable.start is not None else "0"
        if iterable.end is None:
            raise self.fail("an open-ended range", expr)
        end = self.expr(iterable.end)
        op = "<=" if iterable.inclusive else "<"
        var = expr.pattern.name
        lines = [
            "({",
            f"for (long long {var} = {start}; {var} {op} {end}; {var} += 1) {{",
        ]
        self.block_to_lines(expr.body, lines, loop_body=True)
        lines.append("}")
        lines.append("})")
        return " ".join(lines)

    # -- vectors and results ---------------------------------------------

    def vec_method(
        self, expr: irl.EMethod, ty: Ty, recv: str, name: str, args: list[str]
    ) -> str:
        """An array and a vector are the same value here, so one method table serves both."""
        if not ty.args:
            raise self.fail(f"{ty.text} with no element type", expr)
        suffix = self.payload_name(ty.args[0])
        self.c_type(Ty("vec", (ty.args[0],)), "Vec")
        if name == "len":
            return f"_pl_vec_{suffix}_len({recv})"
        if name == "push":
            return f"_pl_vec_{suffix}_push(&{recv}, {args[0]})"
        if name == "pop":
            return f"_pl_vec_{suffix}_pop(&{recv})"
        if name == "first":
            return f"_pl_vec_{suffix}_first({recv})"
        if name == "last":
            return f"_pl_vec_{suffix}_last({recv})"
        if name == "get":
            return f"_pl_vec_{suffix}_get({recv}, {args[0]})"
        if name in {"clone", "into_iter"}:
            return recv
        raise self.fail(f"`{name}` on {ty.text} has no C form", expr)

    def array_length(self, expr: irl.Expr | None) -> str:
        if isinstance(expr, irl.EArray):
            return str(len(expr.elems))
        raise self.fail("an array whose length is not a literal", expr)

    def vec_typedefs(self) -> str:
        out = Emitter()
        for name, element in sorted(self.vecs.items()):
            storage = self.c_type(element, f"Vec<{element.text}> element")
            out.line(
                f"typedef struct {{ {storage} *data; long long len; long long cap; }} _PlVec_{name};"
            )
        return out.text().rstrip("\n")

    def vec_decls(self) -> str:
        out = Emitter()
        for name, element in sorted(self.vecs.items()):
            storage = self.c_type(element, f"Vec<{element.text}> element")
            option = self.c_type(opt(element), "Vec payload Option")
            out.line(f"static _PlVec_{name} _pl_vec_{name}_new(void) {{")
            with out.indent():
                out.line(
                    f"_PlVec_{name} out; out.data = NULL; out.len = 0; out.cap = 0; return out;"
                )
            out.line("}")
            out.line(
                f"static _PlVec_{name} _pl_vec_{name}_from({storage} *items, long long count) {{"
            )
            with out.indent():
                out.line(f"_PlVec_{name} out = _pl_vec_{name}_new();")
                out.line("if (count > 0) {")
                with out.indent():
                    out.line(
                        f"out.data = ({storage} *)malloc(sizeof({storage}) * (size_t)count);"
                    )
                    out.line(
                        "memcpy(out.data, items, sizeof("
                        + storage
                        + ") * (size_t)count);"
                    )
                    out.line("out.len = count; out.cap = count;")
                out.line("}")
                out.line("return out;")
            out.line("}")
            out.line(
                f"static void _pl_vec_{name}_reserve(_PlVec_{name} *vec, long long need) {{"
            )
            with out.indent():
                out.line("if (vec->cap >= need) { return; }")
                out.line("long long cap = vec->cap > 0 ? vec->cap : 4;")
                out.line("while (cap < need) { cap *= 2; }")
                out.line(
                    f"vec->data = ({storage} *)realloc(vec->data, sizeof({storage}) * (size_t)cap);"
                )
                out.line("vec->cap = cap;")
            out.line("}")
            out.line(
                f"static void _pl_vec_{name}_push(_PlVec_{name} *vec, {storage} item) {{"
            )
            with out.indent():
                out.line(f"_pl_vec_{name}_reserve(vec, vec->len + 1);")
                out.line("vec->data[vec->len] = item;")
                out.line("vec->len += 1;")
            out.line("}")
            out.line(
                f"static long long _pl_vec_{name}_len(_PlVec_{name} vec) {{ return vec.len; }}"
            )
            out.line(
                f"static long long _pl_vec_{name}_index("
                f"const {storage} *data, long long len, long long index) {{"
            )
            with out.indent():
                out.line("if (index < 0) { index += len; }")
                out.line(
                    "if (index < 0 || index >= len) { "
                    'fprintf(stderr, "index out of bounds: len=%lld index=%lld\\n", '
                    "len, index); exit(1); }"
                )
                out.line("return index;")
            out.line("}")
            out.line(f"static {option} _pl_vec_{name}_pop(_PlVec_{name} *vec) {{")
            with out.indent():
                out.line(f"if (vec->len <= 0) {{ return _pl_opt_{name}_none(); }}")
                out.line("vec->len -= 1;")
                out.line(f"return _pl_opt_{name}_some(vec->data[vec->len]);")
            out.line("}")
            out.line(f"static {option} _pl_vec_{name}_first(_PlVec_{name} vec) {{")
            with out.indent():
                out.line(f"if (vec.len <= 0) {{ return _pl_opt_{name}_none(); }}")
                out.line(f"return _pl_opt_{name}_some(vec.data[0]);")
            out.line("}")
            out.line(f"static {option} _pl_vec_{name}_last(_PlVec_{name} vec) {{")
            with out.indent():
                out.line(f"if (vec.len <= 0) {{ return _pl_opt_{name}_none(); }}")
                out.line(f"return _pl_opt_{name}_some(vec.data[vec.len - 1]);")
            out.line("}")
            out.line(
                f"static {option} _pl_vec_{name}_get(_PlVec_{name} vec, long long index) {{"
            )
            with out.indent():
                out.line(
                    f"if (index < 0 || index >= vec.len) {{ return _pl_opt_{name}_none(); }}"
                )
                out.line(f"return _pl_opt_{name}_some(vec.data[index]);")
            out.line("}")
        return out.text().rstrip("\n")

    def result_decls(self) -> str:
        out = Emitter()
        for name, value_ty in sorted(self.results.items()):
            storage = self.c_type(value_ty, f"Result<{value_ty.text}, _> value")
            out.line(
                f"typedef struct {{ bool ok; {storage} value; long long error; }} _PlRes_{name};"
            )
            out.line(f"static _PlRes_{name} _pl_res_{name}_ok({storage} value) {{")
            with out.indent():
                out.line(
                    f"_PlRes_{name} out; out.ok = true; out.value = value; out.error = 0; return out;"
                )
            out.line("}")
            out.line(f"static _PlRes_{name} _pl_res_{name}_err(long long error) {{")
            with out.indent():
                out.line(
                    f"_PlRes_{name} out; out.ok = false; out.value = {self.zero(value_ty)}; out.error = error; return out;"
                )
            out.line("}")
            out.line(
                f"static bool _pl_res_{name}_is_ok(_PlRes_{name} value) {{ return value.ok; }}"
            )
            out.line(
                f"static bool _pl_res_{name}_is_err(_PlRes_{name} value) {{ return !value.ok; }}"
            )
            out.line(f"static {storage} _pl_res_{name}_unwrap(_PlRes_{name} value) {{")
            with out.indent():
                out.line("if (!value.ok) {")
                with out.indent():
                    out.line(
                        'fprintf(stderr, "unwrap on an Err(%lld) Result\\n", value.error);'
                    )
                    out.line("exit(1);")
                out.line("}")
                out.line("return value.value;")
            out.line("}")
            out.line(
                f"static {storage} _pl_res_{name}_unwrap_or(_PlRes_{name} value, {storage} fallback) {{"
            )
            with out.indent():
                out.line("return value.ok ? value.value : fallback;")
            out.line("}")
            out.line(
                f"static _PlRes_{name} _pl_res_{name}_propagate_error(_PlRes_{name} value) {{ return value; }}"
            )
        return out.text().rstrip("\n")

    # -- printing --------------------------------------------------------

    def _parse_format_spec(self, spec: str):
        """Parse a Rust format spec subset. Returns dict or None if unparseable."""
        s = spec
        align = None
        fill = None
        # fill + align
        if len(s) >= 2 and s[1] in "<>^":
            fill = s[0]
            if fill != " ":
                return None
            align = s[1]
            s = s[2:]
        elif len(s) >= 1 and s[0] in "<>^":
            align = s[0]
            s = s[1:]
        # sign
        sign = ""
        if s and s[0] in "+- ":
            sign = s[0]
            s = s[1:]
        # #
        hash_flag = False
        if s.startswith("#"):
            hash_flag = True
            s = s[1:]
        # 0 flag
        zero = False
        if s.startswith("0"):
            zero = True
            s = s[1:]
        # width
        width = ""
        while s and s[0].isdigit():
            width += s[0]
            s = s[1:]
        # precision
        precision = None
        if s.startswith("."):
            s = s[1:]
            prec = ""
            while s and s[0].isdigit():
                prec += s[0]
                s = s[1:]
            precision = prec
        typ = s
        s = ""
        # validate typ charset
        if typ not in {"", "d", "x", "X", "o", "b", "s", "c"}:
            return None
        return {
            "align": align,
            "fill": fill,
            "sign": sign,
            "hash": hash_flag,
            "zero": zero,
            "width": width,
            "precision": precision,
            "type": typ,
        }

    def conversion(self, ty: Ty | None, spec: str = "") -> str:
        if ty is None:
            ty_kind = "i64"
        else:
            ty_kind = ty.kind
        # Base conversion for a bare `{}`.
        if ty_kind == "i64":
            base_letter = "d"
            base = "%lld"
        elif ty_kind == "f64":
            base_letter = "s"  # floats go through _pl_f64 -> string
            base = "%s"
        elif ty_kind == "bool":
            base_letter = "s"
            base = "%s"
        elif ty_kind == "char":
            base_letter = "c"
            base = "%c"
        elif ty_kind == "str":
            base_letter = "s"
            base = "%s"
        elif ty_kind == "struct":
            raise self.fail(f"printing a {ty.text} has no C form")
        elif ty_kind == "result":
            raise self.fail(f"printing a {ty.text} has no C form")
        else:
            base_letter = "d"
            base = "%lld"

        if spec == "":
            return base
        # `?` is handled by the caller before reaching here; reject unknown.
        if spec == "?":
            if ty_kind in {"i64", "f64", "bool", "char", "str"}:
                return base
            raise self.fail(f"the format spec `{{:{spec}}}` has no C form")

        parsed = self._parse_format_spec(spec)
        if parsed is None:
            raise self.fail(f"the format spec `{{:{spec}}}` has no C form")

        if ty_kind == "str":
            if parsed["align"] == "^":
                raise self.fail(f"the format spec `{{:{spec}}}` has no C form")
            if parsed["type"] not in {"", "s"}:
                raise self.fail(f"the format spec `{{:{spec}}}` has no C form")
            if parsed["hash"] or parsed["sign"] or parsed["zero"]:
                raise self.fail(f"the format spec `{{:{spec}}}` has no C form")
            align_flag = "-" if parsed["align"] == "<" else ""
            width = parsed["width"]
            prec = parsed["precision"]
            if prec is not None:
                if width:
                    return f"%{align_flag}{width}.{prec}s"
                return f"%.{prec}s"
            if width:
                return f"%{align_flag}{width}s"
            return "%s"

        if ty_kind == "bool":
            if parsed["align"] == "^":
                raise self.fail(f"the format spec `{{:{spec}}}` has no C form")
            if parsed["type"] not in {"", "s"}:
                raise self.fail(f"the format spec `{{:{spec}}}` has no C form")
            if parsed["precision"] is not None:
                raise self.fail(f"the format spec `{{:{spec}}}` has no C form")
            if parsed["hash"] or parsed["sign"] or parsed["zero"]:
                raise self.fail(f"the format spec `{{:{spec}}}` has no C form")
            align_flag = "-" if parsed["align"] == "<" else ""
            width = parsed["width"]
            if width:
                return f"%{align_flag}{width}s"
            return "%s"

        if ty_kind == "char":
            if parsed["align"] == "^":
                raise self.fail(f"the format spec `{{:{spec}}}` has no C form")
            if parsed["type"] not in {"", "c"}:
                raise self.fail(f"the format spec `{{:{spec}}}` has no C form")
            if parsed["precision"] is not None:
                raise self.fail(f"the format spec `{{:{spec}}}` has no C form")
            if parsed["hash"] or parsed["sign"] or parsed["zero"]:
                raise self.fail(f"the format spec `{{:{spec}}}` has no C form")
            align_flag = "-" if parsed["align"] == "<" else ""
            width = parsed["width"]
            if width:
                return f"%{align_flag}{width}c"
            return "%c"

        if ty_kind == "f64":
            if parsed["align"] == "^":
                raise self.fail(f"the format spec `{{:{spec}}}` has no C form")
            if parsed["type"] not in {"", "f", "e", "E", "g", "G"}:
                raise self.fail(f"the format spec `{{:{spec}}}` has no C form")
            if parsed["hash"] and parsed["type"] not in {"e", "E", "g", "G", "a", "A"}:
                raise self.fail(f"the format spec `{{:{spec}}}` has no C form")
            # Width/align only: keep the shortest round-trip printer.
            if (
                parsed["precision"] is None
                and parsed["type"] == ""
                and not parsed["sign"]
                and not parsed["hash"]
                and not parsed["zero"]
            ):
                align_flag = "-" if parsed["align"] == "<" else ""
                width = parsed["width"]
                if width:
                    return f"%{align_flag}{width}s"
                return "%s"
            # sign/zero/hash require a numeric format; fall through.
            align_flag = "-" if parsed["align"] == "<" else ""
            sign_flag = "+" if parsed["sign"] == "+" else (" " if parsed["sign"] == " " else "")
            hash_flag = "#" if parsed["hash"] else ""
            zero = "0" if parsed["zero"] else ""
            width = parsed["width"]
            prec = parsed["precision"]
            prec_str = f".{prec}" if prec is not None else ""
            letter = parsed["type"] if parsed["type"] else "f"
            return f"%{align_flag}{sign_flag}{hash_flag}{zero}{width}{prec_str}{letter}"

        # i64
        if parsed["align"] == "^":
            raise self.fail(f"the format spec `{{:{spec}}}` has no C form")
        if parsed["precision"] is not None:
            raise self.fail(f"the format spec `{{:{spec}}}` has no C form")
        typ = parsed["type"]
        if typ in {"", "d"}:
            letter = "d"
        elif typ == "x":
            letter = "x"
        elif typ == "X":
            letter = "X"
        elif typ == "o":
            letter = "o"
        else:
            raise self.fail(f"the format spec `{{:{spec}}}` has no C form")
        # binary has no printf letter: reject.
        if parsed["type"] == "b":
            raise self.fail(f"the format spec `{{:{spec}}}` has no C form")
        flags = ""
        if parsed["align"] == "<":
            flags += "-"
        if parsed["hash"]:
            flags += "#"
        if parsed["sign"] == "+":
            flags += "+"
        elif parsed["sign"] == " ":
            flags += " "
        zero = "0" if parsed["zero"] else ""
        width = parsed["width"]
        # zero-pad only meaningful with width; keep as requested.
        conv = "%" + flags + zero + width + "ll" + letter
        # octal/hex don't take 'll'? they do: %llx, %llo, %llX
        return conv

    def printf(self, args: list[irl.Expr], newline: bool) -> str:
        tail = "\n" if newline else ""
        values: list[str] = []
        if args and isinstance(args[0], irl.EStr) and len(args) == 1:
            # Nothing to substitute, so the text is printed as written.
            return f"printf({c_string(args[0].value.replace('%', '%%') + tail)})"
        if args and isinstance(args[0], irl.EStr):
            pieces, specs = split_format_fields(args[0].value)
            escaped = [piece.replace("%", "%%") for piece in pieces]
            if len(specs) != len(args) - 1:
                raise self.fail(
                    "a format string whose placeholder count does not match its arguments"
                )
            # Validate each spec and build its conversion.
            conversions = []
            for spec, arg in zip(specs, args[1:]):
                if spec == "":
                    conversions.append(self.conversion(arg.ty, ""))
                    continue
                if (
                    spec == "?"
                    and arg.ty is not None
                    and arg.ty.kind in {"i64", "f64", "bool", "char"}
                ):
                    conversions.append(self.conversion(arg.ty, "?"))
                    continue
                # Supported subset (G-06): validate by building conversion.
                conversions.append(self.conversion(arg.ty, spec))
            body = escaped[0]
            for index, conv in enumerate(conversions):
                body += conv + escaped[index + 1]
            body += tail
            values = [
                self.printf_value(arg, conv, spec)
                for arg, conv, spec in zip(args[1:], conversions, specs)
            ]
            template = c_string(body)
        else:
            conversions = [self.conversion(arg.ty) for arg in args]
            body = " ".join(conversions) + tail
            values = [
                self.printf_value(arg, conv) for arg, conv in zip(args, conversions)
            ]
            template = c_string(body)
        call = f"printf({template}" + (f", {', '.join(values)}" if values else "") + ")"
        return call

    def printf_value(self, arg: irl.Expr, conversion: str, spec: str = "") -> str:
        """The argument for one conversion; floats go through `_pl_f64`."""
        inner = self.expr(arg)
        if arg.ty is not None and arg.ty.kind == "f64" and conversion.endswith("s"):
            return f"_pl_f64((double)({inner}))"
        if arg.ty is not None and arg.ty.kind == "bool" and conversion.endswith("s"):
            return f'(({inner}) ? "true" : "false")'
        if arg.ty is not None and arg.ty.kind == "str" and spec == "?":
            self.uses_debug_str = True
            return f"_pl_debug_str({inner})"
        return inner

    def expr_macro(self, expr: irl.EMacro) -> str:
        name = expr.path.rstrip("!")
        if name == "println":
            return self.printf(expr.args, newline=True)
        if name == "print":
            return self.printf(expr.args, newline=False)
        if name == "select":
            return self.select_macro(expr)
        if name == "join":
            raise self.fail(
                "`join!` needs a coroutine runtime, which this lane does not model",
                expr,
            )
        raise self.fail(f"the `{expr.path}` macro has no C form", expr)
