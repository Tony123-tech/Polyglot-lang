"""The export surface a foreign caller is allowed to see (FFI contract, v1).

`pub` already means "visible across an import". This module gives it a second,
stricter meaning at the foreign-function boundary: a `pub fn` may only be
exported to Python, C or Zig when every type in its signature has a mapping
that both sides can agree on without guessing.

The rules are deliberately narrower than the language:

* scalars, `String`, `Option<T>`, `Result<T, E>`, `Vec<T>` and `#[repr(C)]`
  structs whose fields are themselves exportable;
* no references, slices, arrays, tuples, generics or enums in v1. A reference
  carries a lifetime no foreign caller can honour; an enum needs a tag layout
  the exporter has not vetted yet.

The checker is pure over the parsed item dictionaries, so it can run in the CLI,
in a test and in CI without compiling anything. Codes are `FFI001`..`FFI005`;
they are tool-level findings, not compiler diagnostics, because code
generation for the boundary is not switched on yet (see docs/ffi.md).
"""

from __future__ import annotations

from dataclasses import dataclass

PRIMITIVES = frozenset(
    {
        "i8",
        "i16",
        "i32",
        "i64",
        "u8",
        "u16",
        "u32",
        "u64",
        "isize",
        "usize",
        "f32",
        "f64",
        "bool",
        "String",
    }
)

CONTAINERS = frozenset({"Option", "Result", "Vec"})


@dataclass(frozen=True)
class Finding:
    """One reason a declaration cannot be exported as written."""

    code: str
    item: str
    message: str


def _type_name(ty: dict | None) -> str:
    """A readable spelling for a parsed type node, for the message only."""
    if not ty:
        return "()"
    kind = ty.get("kind")
    if kind == "TypeName":
        args = ty.get("args") or []
        if not args:
            return ty["name"]
        return f"{ty['name']}<" + ", ".join(_type_name(arg) for arg in args) + ">"
    if kind == "TypeRef":
        return f"&{'mut ' if ty.get('mutable') else ''}{_type_name(ty.get('inner'))}"
    if kind == "TypeSlice":
        return f"[{_type_name(ty.get('inner'))}]"
    if kind == "TypeArray":
        return f"[{_type_name(ty.get('inner'))}; N]"
    return kind or "unknown"


def _repr_c(struct: dict) -> bool:
    for attribute in struct.get("attributes") or []:
        if attribute.get("name") == "repr" and attribute.get("args") in {"C", "c"}:
            return True
    return False


def _structs(items: list[dict]) -> dict[str, dict]:
    return {item["name"]: item for item in items if item.get("kind") == "StructDecl"}


def _check_type(
    ty: dict | None,
    structs: dict[str, dict],
    enums: frozenset[str],
    *,
    seen: frozenset[str] = frozenset(),
) -> list[tuple[str, str]]:
    """Return (code, reason) pairs for every unmappable part of *ty*."""
    if ty is None:
        return []
    kind = ty.get("kind")
    if kind != "TypeName":
        if kind in {"TypeRef", "TypeSlice"}:
            return [
                (
                    "FFI001",
                    f"`{_type_name(ty)}` is borrowed; a lifetime cannot cross the "
                    "boundary — take the value (or a `#[repr(C)]` struct) instead",
                )
            ]
        return [
            (
                "FFI003",
                f"`{_type_name(ty)}` has no v1 mapping; export scalars, `String`, "
                "`Option`, `Result`, `Vec` or a `#[repr(C)]` struct",
            )
        ]

    name = ty.get("name") or ""
    args = ty.get("args") or []

    if name in PRIMITIVES:
        return []
    if name == "()":
        return []

    if name == "Option":
        if len(args) != 1:
            return [("FFI003", "`Option` needs exactly one type argument")]
        payload = args[0]
        payload_name = payload.get("name") if payload.get("kind") == "TypeName" else ""
        if payload_name == "Option":
            return [("FFI003", "`Option<Option<T>>` has no single null mapping")]
        if payload_name in CONTAINERS:
            return [
                (
                    "FFI003",
                    f"`Option<{payload_name}<...>>` nests a container outside the "
                    "v1 table",
                )
            ]
        if payload_name == "String":
            return [
                (
                    "FFI003",
                    "`Option<String>` is wider than the v1 table, which maps "
                    "`Option<i64>` and `Option<usize>` only",
                )
            ]
        return _check_type(payload, structs, enums, seen=seen)

    if name == "Result":
        if len(args) != 2:
            return [("FFI003", "`Result` needs exactly two type arguments")]
        findings: list[tuple[str, str]] = []
        for part in args:
            if (
                part.get("kind") == "TypeName"
                and (part.get("name") or "") in CONTAINERS
            ):
                return [
                    (
                        "FFI003",
                        "a nested `Result`/`Option`/`Vec` is outside the v1 "
                        "tagged table",
                    )
                ]
            findings.extend(_check_type(part, structs, enums, seen=seen))
        return findings

    if name == "Vec":
        if len(args) != 1:
            return [("FFI003", "`Vec` needs exactly one type argument")]
        element = args[0]
        if element.get("kind") == "TypeName":
            element_name = element.get("name") or ""
            if element_name in CONTAINERS:
                return [
                    (
                        "FFI003",
                        f"`Vec<{element_name}<...>>` nests a container; v1 exports a "
                        "flat `Vec` only",
                    )
                ]
        inner = _check_type(element, structs, enums, seen=seen)
        if inner:
            return inner
        return []

    if name in structs:
        struct = structs[name]
        if args:
            return [
                (
                    "FFI002",
                    f"`{name}` is generic; v1 has no monomorphised export, so the "
                    "caller cannot name the instantiation",
                )
            ]
        if name in seen:
            return []
        if not _repr_c(struct):
            return [
                (
                    "FFI004",
                    f"`{name}` is a struct without `#[repr(C)]`; field order is not "
                    "guaranteed, so a foreign caller cannot read its layout",
                )
            ]
        findings = []
        for field in struct.get("fields") or []:
            findings.extend(_check_type(field[1], structs, enums, seen=seen | {name}))
        return findings

    if name in enums:
        return [("FFI003", f"`{name}` is an enum; tagged layouts are not vetted in v1")]

    return [
        (
            "FFI003",
            f"`{name}` is not a known exportable type; a nominal type needs "
            "`#[repr(C)]` and exportable fields",
        )
    ]


def _declared_enums(items: list[dict]) -> set[str]:
    return {item["name"] for item in items if item.get("kind") == "EnumDecl"}


def check_items(items: list[dict]) -> list[Finding]:
    """Every finding for a parsed program, in declaration order."""
    structs = _structs(items)
    enums = frozenset(_declared_enums(items))
    findings: list[Finding] = []
    exported: dict[str, str] = {}

    for item in items:
        if item.get("kind") != "FnDecl" or not item.get("is_pub"):
            continue
        name = item.get("name") or "<anonymous>"
        if name == "main":
            continue

        if item.get("is_async") or item.get("is_unsafe"):
            kind = "async" if item.get("is_async") else "unsafe"
            findings.append(
                Finding(
                    "FFI003",
                    f"pub {kind} fn {name}",
                    f"{kind} exports are not in v1; the foreign caller has no "
                    "mapping for the suspension or unchecked contract",
                )
            )
            continue

        if item.get("generics"):
            findings.append(
                Finding(
                    "FFI002",
                    f"pub fn {name}",
                    "the function is generic; v1 cannot export an uninstantiated "
                    "signature",
                )
            )
            continue

        label = f"pub fn {name}"
        for parameter in item.get("params") or []:
            pattern = parameter.get("pattern") or {}
            argument = pattern.get("name") or "<pattern>"
            for code, reason in _check_type(
                parameter.get("ty"), structs, enums, seen=frozenset({name})
            ):
                findings.append(
                    Finding(code, label, f"parameter `{argument}`: {reason}")
                )
        for code, reason in _check_type(
            item.get("ret"), structs, enums, seen=frozenset({name})
        ):
            findings.append(Finding(code, label, f"return type: {reason}"))

        if name in exported:
            findings.append(
                Finding(
                    "FFI005",
                    label,
                    "another `pub fn` already exports this name; the foreign symbol "
                    "would collide",
                )
            )
        else:
            exported[name] = label

    return findings


def check_source(source: str) -> list[Finding]:
    """Parse *source* and return its FFI findings (empty means exportable)."""
    from compiler.frontend.parsing import parse_items

    return check_items(parse_items(source))


__all__ = ["Finding", "check_items", "check_source"]
