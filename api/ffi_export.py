"""Generate the foreign-call artifacts promised by docs/ffi.md.

One library file in, one artifact per backend out:

* ``lib.py`` — the Python lane's translation, with exported names wrapped so
  ``Option`` becomes ``None | value`` and ``Result`` raises ``Error``;
* ``lib.c`` / ``lib.h`` — the C99 lane's source with exported functions renamed
  ``<stem>_<fn>``, plus a standalone header for scalar signatures;
* ``lib.zig`` — the Zig lane's source, which already emits ``export fn
  __cabi_<fn>`` wrappers.

Capability is per backend and stated, not implied. The C99 header is written for
the shapes the lane can build today: scalars, String, Vec<i64>,
Option<i64|usize>, Result<i64, i64|String>, and `#[repr(C)]` structs with scalar
fields. A wider payload or a heap-owning struct field gets a refusal for that
backend instead of a file that looks complete. Zig is not compiled here because
the VM has no ``zig``, so the source is delivered and the test asserts the
wrapper symbol, not a build.
"""

from __future__ import annotations

import ast
import dataclasses
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from compiler.analysis.ffi_surface import check_items
from compiler.frontend.parsing import parse_items

SCALARS = {
    "i8": "int8_t",
    "i16": "int16_t",
    "i32": "int32_t",
    "i64": "int64_t",
    "u8": "uint8_t",
    "u16": "uint16_t",
    "u32": "uint32_t",
    "u64": "uint64_t",
    "isize": "ptrdiff_t",
    "usize": "size_t",
    "f32": "float",
    "f64": "double",
    "bool": "bool",
}


@dataclass
class Export:
    """What one run wrote, and what it refused to write."""

    stem: str
    written: dict[str, Path] = field(default_factory=dict)
    refused: dict[str, str] = field(default_factory=dict)
    items: list[dict] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.refused


def _exports(items: list[dict]) -> list[dict]:
    return [
        item
        for item in items
        if item.get("kind") == "FnDecl"
        and item.get("is_pub")
        and item.get("name") != "main"
    ]


def _return_name(item: dict) -> str:
    return (item.get("ret") or {}).get("name", "()")


def _argument_names(item: dict) -> list[str]:
    names = []
    for index, parameter in enumerate(item.get("params") or []):
        pattern = parameter.get("pattern") or {}
        names.append(pattern.get("name") or f"a{index}")
    return names


def _python_source(items: list[dict], exports: list[dict], program, stem: str) -> str:
    """The lane's translation with boundary conversions around each export."""
    from backends.python.translator import translate_rust

    module = translate_rust(program)
    exported = {item["name"] for item in exports}

    class Rename(ast.NodeTransformer):
        """Keep the lane's functions under `_poly_` names."""

        def visit_FunctionDef(self, node: ast.FunctionDef) -> ast.FunctionDef:
            if node.name in exported:
                node.name = f"_poly_{node.name}"
            return node

    module = Rename().visit(module)
    body = ast.unparse(ast.fix_missing_locations(module))

    prelude = (
        "from backends.python.translator import (\n"
        "    _Option, _Result, _ResultErrSentinel, _runtime_cast as _cast,\n"
        ")\n\n\n"
        "class Error(Exception):\n"
        f'    """A `Result::Err` crossed the `{stem}` boundary."""\n\n'
        "    def __init__(self, code):\n"
        "        self.code = code\n"
        '        super().__init__(f"{code}")\n\n\n'
    )
    wrappers: list[str] = []
    for item in exports:
        name = item["name"]
        arguments = ", ".join(_argument_names(item))
        returned = _return_name(item)
        if returned == "Option":
            wrappers.append(
                f"def {name}({arguments}):\n"
                f"    value = _poly_{name}({arguments})\n"
                "    return None if value.is_none() else value.unwrap()\n"
            )
        elif returned == "Result":
            wrappers.append(
                f"def {name}({arguments}):\n"
                f"    value = _poly_{name}({arguments})\n"
                "    if value.is_err():\n"
                "        raise Error(value.err().unwrap())\n"
                "    return value.unwrap()\n"
            )
        elif returned == "Vec":
            wrappers.append(
                f"def {name}({arguments}):\n"
                f"    return list(_poly_{name}({arguments}))\n"
            )
        else:
            wrappers.append(
                f"def {name}({arguments}):\n    return _poly_{name}({arguments})\n"
            )
    names = ", ".join(f'"{item["name"]}"' for item in exports)
    return (
        prelude + body + "\n\n\n" + "\n\n".join(wrappers) + f"\n\n__all__ = [{names}]\n"
    )


#: Struct fields the exporter can mirror without an ownership conversion.
_STRUCT_FIELD_TYPES = {
    "i64": "int64_t",
    "usize": "size_t",
    "f64": "double",
    "bool": "bool",
}

#: The tagged ABI types and the lane-internal spelling each maps onto.
_OPTIONS = {
    "poly_option_i64": ("int64_t", "pg_option_i64"),
    "poly_option_usize": ("size_t", "pg_option_usize"),
}
_RESULTS = {
    "poly_result_i64_i64": ("int64_t", "int64_t", "pg_result_i64_i64"),
    "poly_result_i64_string": (
        "int64_t",
        "poly_string",
        "pg_result_i64_String",
    ),
}


def _is_repr_c(item: dict) -> bool:
    return any(
        attribute.get("name") == "repr" and (attribute.get("args") or "") in {"C", "c"}
        for attribute in item.get("attributes") or []
    )


def _c99_structs(items: list[dict]) -> dict[str, list[tuple[str, str]]]:
    """Public layouts for every `#[repr(C)]` struct with scalar fields."""
    structs: dict[str, list[tuple[str, str]]] = {}
    for item in items:
        if item.get("kind") != "StructDecl" or not _is_repr_c(item):
            continue
        fields: list[tuple[str, str]] = []
        for field_name, field_ty, _public in item.get("fields") or []:
            name = (field_ty or {}).get("name", "")
            ctype = _STRUCT_FIELD_TYPES.get(name)
            if ctype is None or (field_ty or {}).get("args"):
                fields = []
                break
            fields.append((field_name, ctype))
        if fields:
            structs[item["name"]] = fields
    return structs


def _tagged_name(name: str, args: list[dict]) -> str | None:
    """The public ABI spelling for an Option/Result instantiation."""
    if name == "Option" and len(args) == 1:
        payload = (args[0] or {}).get("name")
        if payload == "i64":
            return "poly_option_i64"
        if payload == "usize":
            return "poly_option_usize"
        return None
    if name == "Result" and len(args) == 2:
        ok = (args[0] or {}).get("name")
        err = (args[1] or {}).get("name")
        if ok == "i64" and err == "i64":
            return "poly_result_i64_i64"
        if ok == "i64" and err == "String":
            return "poly_result_i64_string"
    return None


def _c99_abi_type(ty: dict, structs: dict[str, list[tuple[str, str]]]) -> str | None:
    """The C ABI type a value crosses as, or None if unsupported."""
    name = (ty or {}).get("name", "")
    if name in structs:
        return name
    if name in SCALARS:
        return SCALARS[name]
    if name == "String":
        return "poly_string"
    if name == "Vec":
        args = (ty or {}).get("args") or []
        if len(args) == 1 and (args[0] or {}).get("name") == "i64":
            return "poly_vec_i64"
        return None
    if name in {"Option", "Result"}:
        return _tagged_name(name, (ty or {}).get("args") or [])
    return None


def _c99_param_type(
    ty: dict, structs: dict[str, list[tuple[str, str]]] | None = None
) -> str | None:
    """The C ABI type a parameter crosses as, or None if unsupported."""
    return _c99_abi_type(ty, structs or {})


def _c99_return_type(
    ret: dict, structs: dict[str, list[tuple[str, str]]] | None = None
) -> str | None:
    """`void` for `()`, otherwise one of the exported C ABI types."""
    name = (ret or {}).get("name", "()")
    if name == "()":
        return "void"
    return _c99_abi_type(ret, structs or {})


def _c99_layout(
    exports: list[dict], stem: str, structs: dict[str, list[tuple[str, str]]]
) -> tuple[str, set[str]] | None:
    """Header prototypes and the ABI helpers they need, or None if unsupported."""
    used: set[str] = set()
    prototypes: list[str] = []
    for item in exports:
        returned = _c99_return_type(item.get("ret") or {}, structs)
        if returned is None:
            return None
        parameters = []
        for index, parameter in enumerate(item.get("params") or []):
            ctype = _c99_param_type(parameter.get("ty") or {}, structs)
            if ctype is None:
                return None
            if ctype in structs:
                used.add("struct")
                used.add(ctype)
            if ctype.startswith("poly_"):
                used.add(ctype)
            if ctype == "poly_string":
                used.add("string_direct")
            name = _argument_names(item)[index]
            parameters.append(f"{ctype} {name}")
        if returned in structs:
            used.add("struct")
            used.add(returned)
        if returned.startswith("poly_"):
            used.add(returned)
            if returned == "poly_string":
                used.add("string_direct")
            if returned == "poly_result_i64_string":
                used.add("string")
        prototypes.append(
            f"{returned} {stem}_{item['name']}({', '.join(parameters) or 'void'});"
        )
    for name in ("poly_string", "poly_vec_i64"):
        if name in used:
            used.add(name)
            if name == "poly_string":
                used.add("string")
    if "poly_result_i64_string" in used:
        used.add("poly_string")
    return "\n".join(prototypes), used


def _c99_header(
    exports: list[dict],
    stem: str,
    guard: str,
    structs: dict[str, list[tuple[str, str]]],
) -> str | None:
    """A standalone header for the C ABI types this lane can actually carry."""
    layout = _c99_layout(exports, stem, structs)
    if layout is None:
        return None
    prototypes, used = layout
    typedefs = ""
    helpers = ""
    if "poly_string" in used:
        typedefs += "typedef struct { const char *data; size_t len; } poly_string;\n"
    if "string_direct" in used:
        helpers += f"void {stem}_string_free(poly_string *s);\n"
    for abi, (payload, _lane) in _OPTIONS.items():
        if abi in used:
            typedefs += (
                f"typedef enum {{ {abi}_some, {abi}_none }} {abi}_tag;\n"
                f"typedef struct {{ {abi}_tag tag; "
                f"union {{ {payload} some; }} payload; }} {abi};\n"
            )
    for abi, (ok, err, _lane) in _RESULTS.items():
        if abi in used:
            typedefs += (
                f"typedef enum {{ {abi}_ok, {abi}_err }} {abi}_tag;\n"
                f"typedef struct {{ {abi}_tag tag; "
                f"union {{ {ok} ok; {err} err; }} payload; }} {abi};\n"
            )
    if "poly_vec_i64" in used:
        typedefs += (
            "typedef struct { int64_t *data; int64_t len; int64_t cap; } "
            "poly_vec_i64;\n"
        )
        helpers += f"void {stem}_vec_i64_free(poly_vec_i64 *v);\n"
    struct_typedefs = ""
    for name, fields in structs.items():
        if name not in used:
            continue
        members = "; ".join(f"{ctype} {fname}" for fname, ctype in fields)
        struct_typedefs += f"typedef struct {{ {members}; }} {name};\n"
    return (
        "/* generated by `polyglot export`; see docs/ffi.md */\n"
        f"#ifndef {guard}\n#define {guard}\n\n"
        "#include <stdbool.h>\n#include <stddef.h>\n#include <stdint.h>\n\n"
        '#ifdef __cplusplus\nextern "C" {\n#endif\n\n'
        + (typedefs + "\n" if typedefs else "")
        + (struct_typedefs + "\n" if struct_typedefs else "")
        + f"{prototypes}\n\n"
        + (helpers + "\n" if helpers else "")
        + "#ifdef __cplusplus\n}\n#endif\n\n"
        f"#endif /* {guard} */\n"
    )


def _c99_convert_param(
    ctype: str,
    name: str,
    local: str,
    structs: dict[str, list[tuple[str, str]]],
) -> tuple[list[str], str]:
    """Declare a lane-internal copy of one public parameter and how to pass it."""
    if ctype in structs:
        fields = ", ".join(f"{name}.{fname}" for fname, _ in structs[ctype])
        return [f"    pg_{ctype} {local} = {{ {fields} }};"], local
    if ctype == "poly_string":
        return [], f"{name}.data"
    if ctype == "poly_vec_i64":
        return (
            [
                f"    pg_vec_i64 {local} = "
                f"{{ (long long *){name}.data, "
                f"(long long){name}.len, (long long){name}.cap }};"
            ],
            local,
        )
    if ctype in _OPTIONS:
        payload, lane = _OPTIONS[ctype]
        tag = f"{name}.tag == {ctype}_some ? {lane}_some : {lane}_none"
        value = f"({payload}){name}.payload.some"
        return (
            [f"    {lane} {local} = {{ {tag}, {{ .some = {value} }} }};"],
            local,
        )
    if ctype in _RESULTS:
        ok, err, lane = _RESULTS[ctype]
        err_value = (
            f"{name}.payload.err.data"
            if err == "poly_string"
            else f"{name}.payload.err"
        )
        lines = [
            f"    {lane} {local};",
            f"    {local}.tag = {name}.tag == {ctype}_ok ? {lane}_ok : {lane}_err;",
            f"    if ({name}.tag == {ctype}_ok) {{",
            f"        {local}.payload.ok = ({ok}){name}.payload.ok;",
            "    } else {",
            f"        {local}.payload.err = {err_value};",
            "    }",
        ]
        return lines, local
    return [], name


def _c99_convert_return(
    ctype: str,
    call: str,
    structs: dict[str, list[tuple[str, str]]],
) -> list[str]:
    """Statements that convert a lane return into the public ABI type."""
    if ctype in structs:
        fields = ", ".join(f"raw.{fname}" for fname, _ in structs[ctype])
        return [
            f"    pg_{ctype} raw = {call};",
            f"    {ctype} out = {{ {fields} }};",
            "    return out;",
        ]
    if ctype in _OPTIONS:
        payload, lane = _OPTIONS[ctype]
        return [
            f"    {lane} raw = {call};",
            f"    {ctype} out;",
            f"    out.tag = raw.tag == {lane}_some ? {ctype}_some : {ctype}_none;",
            f"    out.payload.some = ({payload})raw.payload.some;",
            "    return out;",
        ]
    if ctype in _RESULTS:
        ok, err, lane = _RESULTS[ctype]
        lines = [
            f"    {lane} raw = {call};",
            f"    {ctype} out;",
            f"    out.tag = raw.tag == {lane}_ok ? {ctype}_ok : {ctype}_err;",
        ]
        if err == "poly_string":
            lines += [
                f"    if (raw.tag == {lane}_ok) {{",
                f"        out.payload.ok = ({ok})raw.payload.ok;",
                "    } else {",
                "        out.payload.err.data = raw.payload.err;",
                "        out.payload.err.len = raw.payload.err ? "
                "strlen(raw.payload.err) : 0;",
                "    }",
            ]
        else:
            lines += [
                f"    if (raw.tag == {lane}_ok) {{",
                f"        out.payload.ok = ({ok})raw.payload.ok;",
                "    } else {",
                f"        out.payload.err = ({err})raw.payload.err;",
                "    }",
            ]
        lines.append("    return out;")
        return lines
    return [f"    return {call};"]


def _c99_wrappers(
    exports: list[dict],
    stem: str,
    structs: dict[str, list[tuple[str, str]]],
) -> str:
    """Definitions of the ABI symbols declared in the header.

    The lane keeps its own names (`pg_<fn>`); the exporter renames those to
    `<stem>_<fn>__impl` and writes these wrappers, so the boundary owns the
    conversion instead of asking the lane to know about foreign callers.
    """
    lines: list[str] = []
    if any(
        _c99_param_type(p.get("ty") or {}, structs) == "poly_string"
        or _c99_return_type(item.get("ret") or {}, structs) == "poly_string"
        for item in exports
        for p in (item.get("params") or [{}])
    ):
        lines += [
            f"static char *{stem}__copy_string(const char *value) {{",
            "    if (!value) return 0;",
            "    size_t n = strlen(value);",
            "    char *copy = (char *)malloc(n + 1);",
            "    if (!copy) return 0;",
            "    memcpy(copy, value, n + 1);",
            "    return copy;",
            "}",
            "",
        ]
    for item in exports:
        name = item["name"]
        returned = _c99_return_type(item.get("ret") or {}, structs)
        arguments = _argument_names(item)
        params = item.get("params") or []
        signature = (
            ", ".join(
                f"{_c99_param_type(p.get('ty') or {}, structs)} {arguments[i]}"
                for i, p in enumerate(params)
            )
            or "void"
        )
        setup: list[str] = []
        call_args: list[str] = []
        for i, parameter in enumerate(params):
            ctype = _c99_param_type(parameter.get("ty") or {}, structs)
            setup_lines, expression = _c99_convert_param(
                ctype, arguments[i], f"raw_{arguments[i]}", structs
            )
            setup.extend(setup_lines)
            call_args.append(expression)
        call = (
            f"{stem}_{name}__impl({', '.join(call_args)})"
            if call_args
            else f"{stem}_{name}__impl()"
        )
        lines.append(f"{returned} {stem}_{name}({signature}) {{")
        lines.extend(setup)
        if returned == "void":
            lines.append(f"    {call};")
        elif returned == "poly_string":
            lines += [
                f"    const char *raw = {call};",
                "    poly_string out;",
                "    out.len = raw ? strlen(raw) : 0;",
                f"    out.data = {stem}__copy_string(raw);",
                "    return out;",
            ]
        elif returned == "poly_vec_i64":
            lines += [
                f"    pg_vec_i64 raw = {call};",
                "    poly_vec_i64 out;",
                "    out.data = (int64_t *)raw.data;",
                "    out.len = (int64_t)raw.len;",
                "    out.cap = (int64_t)raw.cap;",
                "    return out;",
            ]
        elif returned in SCALARS.values():
            lines.append(f"    return {call};")
        else:
            lines.extend(_c99_convert_return(returned, call, structs))
        lines.append("}")
        lines.append("")
    if any(
        _c99_param_type(p.get("ty") or {}, structs) == "poly_string"
        or _c99_return_type(item.get("ret") or {}, structs) == "poly_string"
        for item in exports
        for p in (item.get("params") or [{}])
    ):
        lines += [
            f"void {stem}_string_free(poly_string *s) {{",
            "    if (!s) return;",
            "    free((void *)s->data);",
            "    s->data = 0;",
            "    s->len = 0;",
            "}",
            "",
        ]
    if any(
        _c99_param_type(p.get("ty") or {}, structs) == "poly_vec_i64"
        or _c99_return_type(item.get("ret") or {}, structs) == "poly_vec_i64"
        for item in exports
        for p in (item.get("params") or [{}])
    ):
        lines += [
            f"void {stem}_vec_i64_free(poly_vec_i64 *v) {{",
            "    if (!v) return;",
            "    free(v->data);",
            "    v->data = 0;",
            "    v->len = 0;",
            "    v->cap = 0;",
            "}",
            "",
        ]
    return "\n".join(lines)


def _without_main(program):
    return dataclasses.replace(
        program,
        items=[item for item in program.items if getattr(item, "name", "") != "main"],
    )


def export_file(path: Path, out_dir: Path, backends: tuple[str, ...]) -> Export:
    """Write one artifact per requested backend and report refusals."""
    from api.cli import load_program

    source = path.read_text(encoding="utf-8")
    stem = path.stem
    items = parse_items(source)
    findings = check_items(items)
    if findings:
        detail = "; ".join(f"{f.code} {f.item}" for f in findings)
        raise ValueError(f"not exportable: {detail}")

    exports = _exports(items)
    if not exports:
        raise ValueError("no top-level `pub fn` to export")

    program = _without_main(load_program(str(path)))
    out_dir.mkdir(parents=True, exist_ok=True)
    result = Export(stem=stem, items=items)

    if "python" in backends:
        module_path = out_dir / f"{stem}.py"
        module_path.write_text(
            _python_source(items, exports, program, stem), encoding="utf-8"
        )
        result.written["python"] = module_path

    if "c99" in backends:
        from backends.c99 import codegen

        structs = _c99_structs(items)
        header = _c99_header(exports, stem, f"POLYGLOT_{stem.upper()}_H", structs)
        if header is None:
            result.refused["c99"] = (
                "the C99 lane carries scalars, String, Vec<i64>, Option<i64>, "
                "Option<usize>, Result<i64, i64>, Result<i64, String> and "
                "`#[repr(C)]` structs with scalar fields; this file exports a "
                "wider payload or a struct field the lane cannot mirror, so only "
                "the Python/Zig artifacts were written"
            )
        else:
            emitted = codegen.emit(program)
            for item in exports:
                emitted = re.sub(
                    rf"\bpg_{item['name']}\b", f"{stem}_{item['name']}__impl", emitted
                )
            emitted = (
                "#ifndef _POSIX_C_SOURCE\n"
                "#define _POSIX_C_SOURCE 200809L\n"
                "#endif\n"
                f'#include "{stem}.h"\n\n' + emitted
            )
            emitted += "\n/* C ABI wrappers generated by `polyglot export` */\n"
            emitted += _c99_wrappers(exports, stem, structs)
            c_path = out_dir / f"{stem}.c"
            c_path.write_text(emitted, encoding="utf-8")
            h_path = out_dir / f"{stem}.h"
            h_path.write_text(header, encoding="utf-8")
            result.written["c99"] = c_path
            result.written["c99_header"] = h_path

    if "zig" in backends:
        from zig.backend import ZigCodegen

        zig_source = ZigCodegen(module_name=stem).generate(program)
        zig_path = out_dir / f"{stem}.zig"
        zig_path.write_text(zig_source, encoding="utf-8")
        result.written["zig"] = zig_path

    return result


def _c99_arg_declarations(
    exports: list[dict],
    stem: str,
    structs: dict[str, list[tuple[str, str]]],
) -> tuple[list[str], dict[str, list[str]]]:
    """Local sample values for every parameter, and their call expressions."""
    lines: list[str] = []
    calls: dict[str, list[str]] = {}
    counter = 0
    for item in exports:
        arguments: list[str] = []
        for parameter in item.get("params") or []:
            ty = parameter.get("ty") or {}
            ctype = _c99_param_type(ty, structs)
            name = (parameter.get("pattern") or {}).get("name") or f"a{counter}"
            counter += 1
            local = f"{name}_{counter}"
            if ctype in {
                "int64_t",
                "int32_t",
                "int8_t",
                "int16_t",
                "ptrdiff_t",
                "uint64_t",
                "uint32_t",
                "uint8_t",
                "uint16_t",
                "size_t",
            }:
                lines.append(f"    {ctype} {local} = 1;")
            elif ctype in {"double", "float"}:
                lines.append(f"    {ctype} {local} = 1.0;")
            elif ctype == "bool":
                lines.append(f"    bool {local} = true;")
            elif ctype == "poly_string":
                lines.append(f'    poly_string {local} = {{"polyglot", 8}};')
            elif ctype == "poly_vec_i64":
                lines.append(f"    int64_t {local}_data[] = {{1, 2, 3}};")
                lines.append(f"    poly_vec_i64 {local} = {{{local}_data, 3, 3}};")
            elif ctype in _OPTIONS:
                lines.append(
                    f"    {ctype} {local} = "
                    f"{{ {ctype}_some, {{ .some = ({_OPTIONS[ctype][0]})7 }} }};"
                )
            elif ctype in _RESULTS:
                ok, err, _lane = _RESULTS[ctype]
                if err == "poly_string":
                    lines.append(
                        f"    {ctype} {local} = {{ {ctype}_ok, {{ .ok = ({ok})7 }} }};"
                    )
                else:
                    lines.append(
                        f"    {ctype} {local} = {{ {ctype}_ok, "
                        f"{{ .ok = ({ok})7, .err = ({err})1 }} }};"
                    )
            elif ctype in structs:
                fields = ", ".join("1" for _ in structs[ctype])
                lines.append(f"    {ctype} {local} = {{ {fields} }};")
            else:  # pragma: no cover - `_c99_layout` gates this
                raise ValueError(f"no smoke value for C type {ctype}")
            arguments.append(local)
        calls[item["name"]] = arguments
    return lines, calls


def c99_smoke_main(
    exports: list[dict],
    stem: str,
    structs: dict[str, list[tuple[str, str]]] | None = None,
) -> str:
    """A generated C `main` that calls every export with sample arguments."""
    structs = structs or {}
    declarations, calls = _c99_arg_declarations(exports, stem, structs)
    lines = [
        "/* generated by `polyglot export --run`: one sample call per export */",
        f'#include "{stem}.h"',
        "#include <stdio.h>",
        "",
        "int main(void) {",
        *declarations,
    ]
    for item in exports:
        name = item["name"]
        returned = _c99_return_type(item.get("ret") or {}, structs)
        arguments = ", ".join(calls[name])
        call = f"{stem}_{name}({arguments})"
        if returned == "void":
            lines.append(f"    {call};")
        elif returned == "poly_string":
            lines.extend(
                [
                    f"    poly_string out_{name} = {call};",
                    f'    printf("%.*s\\n", (int)out_{name}.len, out_{name}.data);',
                    f"    {stem}_string_free(&out_{name});",
                ]
            )
        elif returned == "poly_vec_i64":
            lines.extend(
                [
                    f"    poly_vec_i64 out_{name} = {call};",
                    f'    printf("%lld\\n", (long long)out_{name}.len);',
                    f"    {stem}_vec_i64_free(&out_{name});",
                ]
            )
        elif returned in _OPTIONS or returned in _RESULTS:
            lines.append(f'    printf("%d\\n", (int){call}.tag);')
        elif returned in structs:
            first, ctype = structs[returned][0]
            lines.append(f"    {returned} out_{name} = {call};")
            if ctype in {"double", "float"}:
                lines.append(f'    printf("%g\\n", (double)out_{name}.{first});')
            elif ctype in {"int", "bool"}:
                lines.append(f'    printf("%d\\n", (int)out_{name}.{first});')
            else:
                lines.append(f'    printf("%lld\\n", (long long)out_{name}.{first});')
        elif returned in {"double", "float"}:
            lines.append(f'    printf("%g\\n", (double){call});')
        elif returned == "bool":
            lines.append(f'    printf("%d\\n", (int){call});')
        else:
            lines.append(f'    printf("%lld\\n", (long long){call});')
    lines += ["    return 0;", "}", ""]
    return "\n".join(lines)


def run_c99(
    result: Export,
    *,
    main_path: Path | None = None,
    compiler: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Compile the exported C with a main and execute it.

    Without *main_path* the exporter writes a smoke `main` that calls every
    export with sample arguments. A supplied main is compiled as-is and must
    include `<stem>.h`; the header directory is on the include path.
    """
    if "c99" not in result.written or "c99_header" not in result.written:
        raise ValueError(
            "--run needs the c99 backend to have written source and header"
        )
    cc = compiler or shutil.which("cc") or shutil.which("gcc") or shutil.which("clang")
    if cc is None:
        raise RuntimeError("no C compiler found (tried cc, gcc, clang)")
    out_dir = result.written["c99"].parent
    if main_path is None:
        main = out_dir / f"{result.stem}_smoke.c"
        main.write_text(
            c99_smoke_main(
                _exports(result.items), result.stem, _c99_structs(result.items)
            ),
            encoding="utf-8",
        )
    else:
        main = main_path
    executable = out_dir / f"{result.stem}_run"
    build = subprocess.run(
        [
            cc,
            "-std=c99",
            "-O0",
            # `-iquote`, not `-I`: the export directory holds the generated
            # header, and a program called `math.poly` writes `math.h` there.
            # With `-I` that file shadows the system `<math.h>`, so the emitted
            # `#include <math.h>` resolves to the export header and `floor`
            # becomes an implicit declaration. `-iquote` only affects
            # `#include "..."`, which is exactly what the generated header needs.
            "-iquote",
            str(out_dir),
            str(main),
            str(result.written["c99"]),
            "-lm",
            "-o",
            str(executable),
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    if build.returncode != 0:
        raise RuntimeError(f"cc failed:\n{build.stderr}")
    return subprocess.run(
        [str(executable)], capture_output=True, text=True, check=False, timeout=30
    )


__all__ = ["Export", "c99_smoke_main", "export_file", "run_c99"]
