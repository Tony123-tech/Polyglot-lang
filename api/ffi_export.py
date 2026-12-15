"""Generate the foreign-call artifacts promised by docs/ffi.md.

One library file in, one artifact per backend out:

* ``lib.py`` — the Python lane's translation, with exported names wrapped so
  ``Option`` becomes ``None | value`` and ``Result`` raises ``Error``;
* ``lib.c`` / ``lib.h`` — the C99 lane's source with exported functions renamed
  ``<stem>_<fn>``, plus a standalone header for scalar signatures;
* ``lib.zig`` — the Zig lane's source, which already emits ``export fn
  __cabi_<fn>`` wrappers.

Capability is per backend and stated, not implied. The C99 header is written for
scalar signatures only; a file exporting ``Option``/``Vec``/``String``/struct
gets a refusal for that backend instead of a file that looks complete. Zig is
not compiled here because the VM has no ``zig``, so the source is delivered and
the test asserts the wrapper symbol, not a build.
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


def _c99_param_type(ty: dict) -> str | None:
    """The C ABI type a parameter crosses as, or None if unsupported."""
    name = (ty or {}).get("name", "")
    if name in SCALARS:
        return SCALARS[name]
    if name == "String":
        return "poly_string"
    if name == "Vec":
        args = (ty or {}).get("args") or []
        if len(args) == 1 and (args[0] or {}).get("name") == "i64":
            return "poly_vec_i64"
        return None
    if name == "Option":
        args = (ty or {}).get("args") or []
        if len(args) == 1 and (args[0] or {}).get("name") == "i64":
            return "poly_option_i64"
        return None
    if name == "Result":
        args = (ty or {}).get("args") or []
        if len(args) == 2 and all((arg or {}).get("name") == "i64" for arg in args):
            return "poly_result_i64_i64"
        return None
    return None


def _c99_return_type(ret: dict) -> str | None:
    """The C ABI type a return crosses as, or None if unsupported.

    `()` is `void`; `String` returns a copied `poly_string`; `Vec<i64>` is the
    one owned vector the lane can build today. `Option`/`Result` and other
    vectors stay refused.
    """
    name = (ret or {}).get("name", "()")
    if name == "()":
        return "void"
    if name in SCALARS:
        return SCALARS[name]
    if name == "String":
        return "poly_string"
    if name == "Vec":
        args = ret.get("args") or []
        if len(args) == 1 and (args[0] or {}).get("name") == "i64":
            return "poly_vec_i64"
        return None
    if name == "Option":
        args = ret.get("args") or []
        if len(args) == 1 and (args[0] or {}).get("name") == "i64":
            return "poly_option_i64"
        return None
    if name == "Result":
        args = ret.get("args") or []
        if len(args) == 2 and all((arg or {}).get("name") == "i64" for arg in args):
            return "poly_result_i64_i64"
        return None
    return None


def _c99_layout(exports: list[dict], stem: str) -> tuple[str, str] | None:
    """Header prototypes and the list of ABI helpers, or None if unsupported."""
    uses_string = False
    uses_vec = False
    prototypes: list[str] = []
    for item in exports:
        returned = _c99_return_type(item.get("ret") or {})
        if returned is None:
            return None
        parameters = []
        for index, parameter in enumerate(item.get("params") or []):
            ctype = _c99_param_type(parameter.get("ty") or {})
            if ctype is None:
                return None
            if ctype == "poly_string":
                uses_string = True
            if ctype == "poly_vec_i64":
                uses_vec = True
            name = _argument_names(item)[index]
            parameters.append(f"{ctype} {name}")
        if returned == "poly_string":
            uses_string = True
        if returned == "poly_vec_i64":
            uses_vec = True
        prototypes.append(
            f"{returned} {stem}_{item['name']}({', '.join(parameters) or 'void'});"
        )
    uses_option = any(
        _c99_param_type(p.get("ty") or {}) == "poly_option_i64"
        or _c99_return_type(item.get("ret") or {}) == "poly_option_i64"
        for item in exports
        for p in (item.get("params") or [{}])
    )
    uses_result = any(
        _c99_param_type(p.get("ty") or {}) == "poly_result_i64_i64"
        or _c99_return_type(item.get("ret") or {}) == "poly_result_i64_i64"
        for item in exports
        for p in (item.get("params") or [{}])
    )
    used = " ".join(
        label
        for label, flag in (
            ("string", uses_string),
            ("vec", uses_vec),
            ("option", uses_option),
            ("result", uses_result),
        )
        if flag
    )
    return "\n".join(prototypes), used


def _c99_header(exports: list[dict], stem: str, guard: str) -> str | None:
    """A standalone header for the C ABI types this lane can actually carry."""
    layout = _c99_layout(exports, stem)
    if layout is None:
        return None
    prototypes, used = layout
    used_string = "string" in used
    used_vec = "vec" in used
    typedefs = ""
    helpers = ""
    if used_string:
        typedefs += "typedef struct { const char *data; size_t len; } poly_string;\n"
        helpers += f"void {stem}_string_free(poly_string *s);\n"
    if "option" in used:
        typedefs += (
            "typedef enum { poly_option_i64_some, poly_option_i64_none } "
            "poly_option_i64_tag;\n"
            "typedef struct { poly_option_i64_tag tag; "
            "union { int64_t some; } payload; } poly_option_i64;\n"
        )
    if "result" in used:
        typedefs += (
            "typedef enum { poly_result_i64_i64_ok, poly_result_i64_i64_err } "
            "poly_result_i64_i64_tag;\n"
            "typedef struct { poly_result_i64_i64_tag tag; "
            "union { int64_t ok; int64_t err; } payload; } poly_result_i64_i64;\n"
        )
    if used_vec:
        typedefs += (
            "typedef struct { int64_t *data; int64_t len; int64_t cap; } "
            "poly_vec_i64;\n"
        )
        helpers += f"void {stem}_vec_i64_free(poly_vec_i64 *v);\n"
    return (
        "/* generated by `polyglot export`; see docs/ffi.md */\n"
        f"#ifndef {guard}\n#define {guard}\n\n"
        "#include <stdbool.h>\n#include <stddef.h>\n#include <stdint.h>\n\n"
        '#ifdef __cplusplus\nextern "C" {\n#endif\n\n'
        + (typedefs + "\n" if typedefs else "")
        + f"{prototypes}\n\n"
        + (helpers + "\n" if helpers else "")
        + "#ifdef __cplusplus\n}\n#endif\n\n"
        f"#endif /* {guard} */\n"
    )


def _c99_wrappers(exports: list[dict], stem: str) -> str:
    """Definitions of the ABI symbols declared in the header.

    The lane keeps its own names (`pg_<fn>`); the exporter renames those to
    `<stem>_<fn>__impl` and writes these wrappers, so the boundary owns the
    conversion instead of asking the lane to know about foreign callers.
    """
    lines: list[str] = []
    used_string = any(
        _c99_param_type(p.get("ty") or {}) == "poly_string"
        or _c99_return_type(item.get("ret") or {}) == "poly_string"
        for item in exports
        for p in (item.get("params") or [{}])
    )
    used_vec = any(
        _c99_return_type(item.get("ret") or {}) == "poly_vec_i64"
        or _c99_param_type(p.get("ty") or {}) == "poly_vec_i64"
        for item in exports
        for p in (item.get("params") or [{}])
    )
    used_option = any(
        _c99_param_type(p.get("ty") or {}) == "poly_option_i64"
        or _c99_return_type(item.get("ret") or {}) == "poly_option_i64"
        for item in exports
        for p in (item.get("params") or [{}])
    )
    used_result = any(
        _c99_param_type(p.get("ty") or {}) == "poly_result_i64_i64"
        or _c99_return_type(item.get("ret") or {}) == "poly_result_i64_i64"
        for item in exports
        for p in (item.get("params") or [{}])
    )
    if used_string:
        lines.append("typedef struct { const char *data; size_t len; } poly_string;")
    if used_vec:
        lines.append("typedef pg_vec_i64 poly_vec_i64;")
    if used_option:
        lines.append("typedef pg_option_i64 poly_option_i64;")
    if used_result:
        lines.append("typedef pg_result_i64_i64 poly_result_i64_i64;")
    if used_string or used_vec or used_option or used_result:
        lines.append("")
    if used_string:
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
        returned = _c99_return_type(item.get("ret") or {})
        arguments = _argument_names(item)
        params = item.get("params") or []
        signature = (
            ", ".join(
                f"{_c99_param_type(p.get('ty') or {})} {arguments[i]}"
                for i, p in enumerate(params)
            )
            or "void"
        )
        call_args = ", ".join(
            f"{arguments[i]}.data"
            if _c99_param_type(p.get("ty") or {}) == "poly_string"
            else arguments[i]
            for i, p in enumerate(params)
        )
        call = (
            f"{stem}_{name}__impl({call_args})"
            if call_args
            else f"{stem}_{name}__impl()"
        )
        lines.append(f"{returned} {stem}_{name}({signature}) {{")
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
        elif returned in {"poly_option_i64", "poly_result_i64_i64"}:
            lines.append(f"    return {call};")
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
        else:  # pragma: no cover - `_c99_layout` already refused this shape
            raise ValueError(f"unsupported C99 return {returned}")
        lines.append("}")
        lines.append("")
    if used_string:
        lines += [
            f"void {stem}_string_free(poly_string *s) {{",
            "    if (!s) return;",
            "    free((void *)s->data);",
            "    s->data = 0;",
            "    s->len = 0;",
            "}",
            "",
        ]
    if used_vec:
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

        header = _c99_header(exports, stem, f"POLYGLOT_{stem.upper()}_H")
        if header is None:
            result.refused["c99"] = (
                "the C99 lane carries scalars, String, Vec<i64>, Option<i64> and "
                "Result<i64, i64>; this file exports a struct or a wider payload, "
                "so only the Python/Zig artifacts were written"
            )
        else:
            emitted = codegen.emit(program)
            for item in exports:
                emitted = re.sub(
                    rf"\bpg_{item['name']}\b", f"{stem}_{item['name']}__impl", emitted
                )
            emitted += "\n/* C ABI wrappers generated by `polyglot export` */\n"
            emitted += _c99_wrappers(exports, stem)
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
    exports: list[dict], stem: str
) -> tuple[list[str], dict[str, list[str]]]:
    """Local sample values for every parameter, and their call expressions."""
    lines: list[str] = []
    calls: dict[str, list[str]] = {}
    counter = 0
    for item in exports:
        arguments: list[str] = []
        for parameter in item.get("params") or []:
            ty = parameter.get("ty") or {}
            ctype = _c99_param_type(ty)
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
            elif ctype == "poly_option_i64":
                lines.append(
                    f"    poly_option_i64 {local} = "
                    "{ poly_option_i64_some, { .some = 7 } };"
                )
            elif ctype == "poly_result_i64_i64":
                lines.append(
                    f"    poly_result_i64_i64 {local} = "
                    "{ poly_result_i64_i64_ok, { .ok = 7 } };"
                )
            else:  # pragma: no cover - `_c99_layout` gates this
                raise ValueError(f"no smoke value for C type {ctype}")
            arguments.append(local)
        calls[item["name"]] = arguments
    return lines, calls


def c99_smoke_main(exports: list[dict], stem: str) -> str:
    """A generated C `main` that calls every export with sample arguments."""
    declarations, calls = _c99_arg_declarations(exports, stem)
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
        returned = _c99_return_type(item.get("ret") or {})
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
        elif returned in {"poly_option_i64", "poly_result_i64_i64"}:
            lines.append(f'    printf("%d\\n", (int){call}.tag);')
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
            c99_smoke_main(_exports(result.items), result.stem), encoding="utf-8"
        )
    else:
        main = main_path
    executable = out_dir / f"{result.stem}_run"
    build = subprocess.run(
        [
            cc,
            "-std=c99",
            "-O0",
            "-I",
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
