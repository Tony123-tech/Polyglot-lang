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


def _c99_header(exports: list[dict], stem: str, guard: str) -> str | None:
    """A standalone header for scalar signatures, or None if not scalar."""
    lines: list[str] = []
    for item in exports:
        returned = _return_name(item)
        if returned != "()" and returned not in SCALARS:
            return None
        parameters = []
        for index, parameter in enumerate(item.get("params") or []):
            name = _argument_names(item)[index]
            ctype = SCALARS.get((parameter.get("ty") or {}).get("name", ""))
            if ctype is None:
                return None
            parameters.append(f"{ctype} {name}")
        c_returned = "void" if returned == "()" else SCALARS[returned]
        lines.append(
            f"{c_returned} {stem}_{item['name']}({', '.join(parameters) or 'void'});"
        )
    prototypes = "\n".join(lines)
    return (
        "/* generated by `polyglot export`; see docs/ffi.md */\n"
        f"#ifndef {guard}\n#define {guard}\n\n"
        "#include <stdbool.h>\n#include <stddef.h>\n#include <stdint.h>\n\n"
        '#ifdef __cplusplus\nextern "C" {\n#endif\n\n'
        f"{prototypes}\n\n"
        "#ifdef __cplusplus\n}\n#endif\n\n"
        f"#endif /* {guard} */\n"
    )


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
    result = Export(stem=stem)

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
                "the C99 header is written for scalar signatures only; this file "
                "exports Option/Vec/String/struct"
            )
        else:
            emitted = codegen.emit(program)
            for item in exports:
                emitted = re.sub(
                    rf"\bpg_{item['name']}\b", f"{stem}_{item['name']}", emitted
                )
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


__all__ = ["Export", "export_file"]
