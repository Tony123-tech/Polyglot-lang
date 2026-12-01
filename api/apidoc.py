"""`polyglot docs --generate`: Markdown API reference from `///` comments.

The lexer throws comments away, so this reads the source text and pairs a
contiguous `///` block with the declaration on the next non-comment line.
Pairing by line is deliberate: a doc block belongs to the *next* declaration, not
to the nearest declaration before it, and a blank line between the block and the
declaration breaks the pair — which is what rustdoc does and what readers expect.

The signature on each heading comes from the AST, so a documented `fn` cannot
show a stale argument list. What is not covered: undocumented public items are
listed in a "missing" section instead of being invented, and `///` inside a
function body is not collected.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from backends.move_check import render_type
from compiler.core.ast_nodes import (
    ConstDecl,
    EnumDecl,
    FnDecl,
    ImplBlock,
    StructDecl,
    TraitDecl,
    TypeAlias,
)
from compiler.core.lexer import lex
from compiler.core.parser import parse


@dataclass
class Item:
    kind: str
    name: str
    signature: str
    line: int
    doc: str = ""
    children: list[str] = field(default_factory=list)

    @property
    def documented(self) -> bool:
        return bool(self.doc.strip())


def _doc_blocks(source: str) -> dict[int, str]:
    """Map a declaration line (1-based) to the `///` block directly above it."""
    lines = source.splitlines()
    blocks: dict[int, str] = {}
    pending: list[str] = []

    def flush() -> None:
        pending.clear()

    for index, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        if stripped.startswith("///"):
            text = stripped[3:]
            pending.append(text.removeprefix(" "))
            continue
        if not stripped:
            # a blank line ends the block; a block cannot skip a blank line
            flush()
            continue
        if pending:
            blocks[index] = "\n".join(pending).strip()
            flush()
    return blocks


def _params(fn: FnDecl) -> str:
    parts = []
    for param in fn.params:
        name = getattr(param.pattern, "name", "_")
        parts.append(f"{name}: {render_type(param.ty) or '_'}")
    return ", ".join(parts)


def _signature(fn: FnDecl) -> str:
    ret = render_type(fn.ret) if fn.ret is not None else "()"
    prefix = ""
    if fn.is_pub:
        prefix += "pub "
    if fn.is_async:
        prefix += "async "
    if fn.terminates:
        prefix += "#[terminates] "
    return f"{prefix}fn {fn.name}({_params(fn)}) -> {ret}"


def collect(source: str) -> list[Item]:
    program = parse(lex(source))
    docs = _doc_blocks(source)
    items: list[Item] = []

    for node in program.items:
        if isinstance(node, FnDecl):
            items.append(
                Item(
                    "function",
                    node.name,
                    _signature(node),
                    node.line,
                    docs.get(node.line, ""),
                )
            )
        elif isinstance(node, StructDecl):
            fields = [
                f"{fname}: {render_type(fty) or '_'}"
                for fname, fty, _pub in node.fields
            ]
            items.append(
                Item(
                    "struct",
                    node.name,
                    f"struct {node.name} {{ {', '.join(fields)} }}",
                    node.line,
                    docs.get(node.line, ""),
                    [fname for fname, _fty, _pub in node.fields],
                )
            )
        elif isinstance(node, EnumDecl):
            variants = [variant.name for variant in node.variants]
            items.append(
                Item(
                    "enum",
                    node.name,
                    f"enum {node.name} {{ {', '.join(variants)} }}",
                    node.line,
                    docs.get(node.line, ""),
                    variants,
                )
            )
        elif isinstance(node, TraitDecl):
            items.append(
                Item(
                    "trait",
                    node.name,
                    f"trait {node.name}",
                    node.line,
                    docs.get(node.line, ""),
                )
            )
        elif isinstance(node, TypeAlias):
            items.append(
                Item(
                    "alias",
                    node.name,
                    f"type {node.name} = {render_type(node.ty) or '_'}",
                    node.line,
                    docs.get(node.line, ""),
                )
            )
        elif isinstance(node, ConstDecl):
            items.append(
                Item(
                    "constant",
                    node.name,
                    f"const {node.name}: {render_type(node.ty) or '_'}",
                    node.line,
                    docs.get(node.line, ""),
                )
            )
        elif isinstance(node, ImplBlock):
            owner = render_type(node.ty) or "_"
            trait = f" as {render_type(node.trait)}" if node.trait is not None else ""
            members = [member for member in node.items if isinstance(member, FnDecl)]
            items.append(
                Item(
                    "impl",
                    f"{owner}{trait}",
                    f"impl {owner}{trait}",
                    node.line,
                    docs.get(node.line, ""),
                    [member.name for member in members],
                )
            )
            for member in members:
                items.append(
                    Item(
                        "method",
                        f"{owner}::{member.name}",
                        _signature(member),
                        member.line,
                        docs.get(member.line, ""),
                    )
                )

    return items


def markdown(source: str, title: str, level: int = 1) -> str:
    items = collect(source)
    documented = [item for item in items if item.documented]
    missing = [
        item
        for item in items
        if not item.documented and item.kind in {"function", "struct", "enum", "trait"}
    ]
    heading = "#" * level
    sub = "#" * (level + 1)
    entry = "#" * (level + 2)
    lines = [f"{heading} {title}", ""]
    lines.append(
        f"{len(documented)} of {len(items)} declarations carry a `///` block; "
        f"{len(missing)} public item(s) are undocumented."
    )
    lines.append("")
    for kind in (
        "function",
        "struct",
        "enum",
        "trait",
        "alias",
        "constant",
        "impl",
        "method",
    ):
        group = [item for item in items if item.kind == kind and item.documented]
        if not group:
            continue
        lines.append(f"{sub} {kind.capitalize()}s")
        lines.append("")
        for item in group:
            lines.append(f"{entry} `{item.signature}`")
            lines.append("")
            lines.append(item.doc)
            lines.append("")
    if missing:
        lines.append(f"{sub} Missing docs")
        lines.append("")
        for item in missing:
            lines.append(f"- `{item.signature}` (line {item.line})")
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def build(root: Path, title: str = "Polyglot API") -> str:
    """Concatenate one Markdown section per `.poly` file under ``root``."""
    parts = [f"# {title}", ""]
    files = sorted(root.rglob("*.poly")) if root.is_dir() else [root]
    if not files:
        parts.append("No `.poly` files found.")
    for path in files:
        parts.append(
            markdown(path.read_text(encoding="utf-8"), f"`{path.name}`", level=2)
        )
        parts.append("")
    return "\n".join(parts).rstrip() + "\n"


# -- machine-readable views (docs --json/--coverage/--index/--search) --------


def as_json(source: str) -> str:
    """Serialise the collected items, one object per declaration."""
    import json

    payload = [
        {
            "kind": item.kind,
            "name": item.name,
            "signature": item.signature,
            "line": item.line,
            "documented": item.documented,
            "doc": item.doc,
        }
        for item in collect(source)
    ]
    return json.dumps(payload, ensure_ascii=False, indent=2)


def coverage_line(source: str) -> str:
    items = collect(source)
    documented = [item for item in items if item.documented]
    total = len(items)
    if total == 0:
        return "doc coverage: 0 declarations"
    return f"doc coverage: {len(documented)}/{total} declarations documented"


def search(source: str, term: str) -> list[str]:
    """Lines naming a documented item whose doc mentions ``term``."""
    needle = term.lower()
    out: list[str] = []
    for item in collect(source):
        if item.documented and needle in item.doc.lower():
            first = item.doc.strip().splitlines()[0]
            out.append(f"{item.line}: {item.kind} {item.name} — {first}")
    return out


def index_lines(source: str) -> list[str]:
    """One line per documented item, in source order."""
    out: list[str] = []
    for item in collect(source):
        if not item.documented:
            continue
        first = item.doc.strip().splitlines()[0]
        out.append(f"{item.kind:<9} {item.name:<24} line {item.line:<5} {first}")
    return out


def examples(source: str) -> list[tuple[int, str]]:
    """Fenced ```polyglot blocks inside `///` blocks, with their line numbers."""
    lines = source.splitlines()
    out: list[tuple[int, str]] = []
    start = None
    body: list[str] = []
    fence = False
    for index, raw in enumerate(lines, start=1):
        stripped = raw.strip()
        if stripped.startswith("///"):
            text = stripped[3:].removeprefix(" ")
            if text.strip().startswith("```") and not fence:
                fence = True
                body = []
                start = index
                continue
            if fence and text.strip().startswith("```"):
                out.append((start or index, "\n".join(body).strip() + "\n"))
                fence = False
                continue
            if fence:
                body.append(text)
            continue
        if fence:
            # a code block cannot span a declaration: close it unclosed
            out.append((start or index, "\n".join(body).strip() + "\n"))
            fence = False
        if not stripped:
            continue
    return out


def run_examples(source: str) -> list[tuple[int, str]]:
    """Compile and run each documented example; return (line, failure) pairs."""
    from backends.registry import get_backend
    from compiler.core.lexer import lex
    from compiler.core.parser import parse

    failures: list[tuple[int, str]] = []
    for line, body in examples(source):
        try:
            program = parse(lex(body))
            namespace = get_backend("python", trusted=True).compile(program)
            main = namespace.get("main")
            if callable(main):
                main()
        except Exception as error:
            failures.append((line, f"{type(error).__name__}: {error}"))
    return failures
