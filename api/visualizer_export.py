"""Static exports for the visualizer: SVG, a diff page, an explain page.

The live page draws the AST in the browser, so it has no scene to serialise.
These exports build that scene first: :func:`layout_tree` places every node on a
grid (one column per leaf, one row per depth), and :func:`render_svg` draws the
boxes and edges from that grid.  The result is an ordinary SVG file that opens
without JavaScript and without the server.

Two smaller exports ride on the same tree:

* ``visualizer --diff BEFORE AFTER`` writes the AST diff page that
  ``diff --animate`` already builds, so two programs live in one page.
* ``visualizer --explain FILE`` attaches the explainer text for each diagnostic
  to the nodes on the diagnostic's line.  The index is built by walking the tree
  once and reading each node's ``line``; a node with no line (a synthetic node)
  is never attached to a diagnostic.

The exports are deliberately static.  They do not run a program, and the page
footer says so.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape
from typing import Any

from api.visualizer import analyze

# A full AST can hold thousands of nodes.  An exported drawing is for reading,
# not for proving the whole tree fits on one canvas, so the cap is small and
# the SVG says when it cut the tree.
MAX_EXPORT_NODES = 240
BOX_WIDTH = 150
BOX_HEIGHT = 26
COLUMN_GAP = 18
LEVEL_HEIGHT = 62
MARGIN = 24
LABEL_CHARS = 20


@dataclass(frozen=True)
class Placed:
    """One drawn node: its top-left corner and the text under it."""

    node_id: str
    x: float
    y: float
    label: str
    line: int | None


def _visible_nodes(tree: dict[str, Any]) -> list[dict[str, Any]]:
    """Return the nodes in breadth-first order, up to the export cap."""

    out: list[dict[str, Any]] = []
    queue = [tree]
    while queue and len(out) < MAX_EXPORT_NODES:
        node = queue.pop(0)
        out.append(node)
        queue.extend(node.get("children") or [])
    return out


def _shorten(text: str) -> str:
    text = " ".join(str(text).split())
    if len(text) <= LABEL_CHARS:
        return text
    return text[: LABEL_CHARS - 1] + "…"


def layout_tree(tree: dict[str, Any]) -> tuple[list[Placed], int]:
    """Place the visible tree on a grid and return (nodes, drawn count).

    A leaf owns one column.  A parent sits above the centre of its children, and
    a node whose subtree was cut by :data:`MAX_EXPORT_NODES` is placed as a leaf
    so the drawing keeps the part it can show.
    """

    nodes = _visible_nodes(tree)
    visible_ids = {node.get("id") for node in nodes}
    next_column = [0]

    positions: dict[str, tuple[float, float]] = {}

    def place(node: dict[str, Any], depth: int) -> float:
        children = [
            child
            for child in (node.get("children") or [])
            if child.get("id") in visible_ids
        ]
        if not children:
            column = next_column[0]
            next_column[0] += 1
            x = MARGIN + column * (BOX_WIDTH + COLUMN_GAP)
            y = MARGIN + depth * LEVEL_HEIGHT
        else:
            centres = [place(child, depth + 1) for child in children]
            x = sum(centres) / len(centres)
            y = MARGIN + depth * LEVEL_HEIGHT
        positions[str(node.get("id"))] = (x, y)
        return x

    place(tree, 0)

    placed: list[Placed] = []
    for node in nodes:
        x, y = positions[str(node.get("id"))]
        line = node.get("line")
        placed.append(
            Placed(
                node_id=str(node.get("id")),
                x=x,
                y=y,
                label=_shorten(node.get("label") or node.get("type") or "node"),
                line=int(line) if isinstance(line, int) else None,
            )
        )
    return placed, len(nodes)


def render_svg(source: str, title: str = "AST") -> str:
    """Render ``source`` as a standalone SVG tree."""

    result = analyze(source)
    if not result.get("ok"):
        diagnostics = result.get("diagnostics") or []
        message = diagnostics[0].get("detail") if diagnostics else "parse failed"
        raise ValueError(f"cannot export a tree: {message}")

    tree = (result.get("original") or {}).get("tree")
    if tree is None:
        raise ValueError("cannot export a tree: the source produced no nodes")
    placed, drawn = layout_tree(tree)
    columns = max((node.x for node in placed), default=MARGIN)
    rows = max((node.y for node in placed), default=MARGIN)
    width = int(columns + BOX_WIDTH + MARGIN)
    height = int(rows + BOX_HEIGHT + MARGIN + 24)

    by_id = {node.node_id: node for node in placed}
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}">',
        "<style>",
        "  .box { fill: #ffffff; stroke: #444; stroke-width: 1; }",
        "  .label { font-family: ui-monospace, Menlo, monospace; font-size: 11px; fill: #111; }",
        "  .title { font-family: sans-serif; font-size: 12px; fill: #555; }",
        "  .foot { font-family: sans-serif; font-size: 11px; fill: #666; }",
        "  .edge { stroke: #999; stroke-width: 1; fill: none; }",
        "</style>",
        f'<text class="title" x="{MARGIN}" y="18">{escape(title)}</text>',
    ]

    # Edges: walk the tree once so every visible child gets one line to
    # its parent, and a cut subtree gets no edge pointing at nothing.
    def edges(node: dict[str, Any]) -> None:
        parent = by_id.get(str(node.get("id")))
        if parent is None:
            return
        for child in node.get("children") or []:
            target = by_id.get(str(child.get("id")))
            if target is None:
                continue
            parts.append(
                f'<line class="edge" x1="{parent.x:.1f}" y1="{parent.y + BOX_HEIGHT}" '
                f'x2="{target.x:.1f}" y2="{target.y}"/>'
            )
            edges(child)

    edges(tree)
    for node in placed:
        parts.append(
            f'<rect class="box" x="{node.x - BOX_WIDTH / 2:.1f}" y="{node.y}" '
            f'width="{BOX_WIDTH}" height="{BOX_HEIGHT}" rx="4"/>'
        )
        parts.append(
            f'<text class="label" x="{node.x:.1f}" y="{node.y + 17}" '
            f'text-anchor="middle">{escape(node.label)}</text>'
        )
    note = f"drawn {drawn} node(s)"
    if drawn >= MAX_EXPORT_NODES:
        note += f"; the tree was cut at {MAX_EXPORT_NODES} nodes"
    parts.append(
        f'<text class="foot" x="{MARGIN}" y="{height - 10}">{escape(note)}. '
        "Static export: no JavaScript, and no program was run.</text>"
    )
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


# ---------------------------------------------------------------------------
# Explain page
# ---------------------------------------------------------------------------


def _diagnostics(source: str) -> list[dict[str, Any]]:
    """Run the checks the visualizer can run without executing the program."""

    from api.visualizer import diagnostic
    from backends import get_backend
    from compiler.core.lexer import lex
    from compiler.core.parser import parse

    try:
        program = parse(lex(source))
    except Exception as error:  # lexer and parser share the diagnostic shape
        return [diagnostic(error, source, phase="parse")]
    try:
        get_backend("python", trusted=True).compile(program)
    except Exception as error:  # a compiler error, not a crash
        return [diagnostic(error, source, phase="check")]
    return []


def _nodes_by_line(tree: dict[str, Any]) -> dict[int, list[str]]:
    index: dict[int, list[str]] = {}
    for node in _visible_nodes(tree):
        line = node.get("line")
        if not isinstance(line, int):
            continue
        index.setdefault(line, []).append(
            f"{node.get('type')}: {_shorten(node.get('label') or '')}"
        )
    return index


def render_explain(source: str, name: str = "program") -> str:
    """A static page with each diagnostic and the nodes on its line."""

    from api.cli import _ERROR_EXPLAINERS

    result = analyze(source)
    tree = (result.get("original") or {}).get("tree") or {}
    by_line = _nodes_by_line(tree)
    diagnostics = _diagnostics(source)

    rows = []
    for item in diagnostics:
        code = item.get("code") or "?"
        explainer = _ERROR_EXPLAINERS.get(code, {})
        line = item.get("line")
        nodes = by_line.get(line, []) if isinstance(line, int) else []
        rows.append(
            "<section>"
            f"<h2><code>{escape(code)}</code> {escape(explainer.get('title', 'diagnostic'))}</h2>"
            f'<p class="msg">{escape(item.get("message", ""))}</p>'
            f"<p><strong>Meaning.</strong> {escape(explainer.get('meaning', 'No explainer for this code.'))}</p>"
            f"<p><strong>Tip.</strong> {escape(explainer.get('tip', ''))}</p>"
            f'<p class="nodes"><strong>Nodes on line {escape(str(line))}.</strong> '
            + ("; ".join(escape(node) for node in nodes) if nodes else "none")
            + "</p></section>"
        )
    if not rows:
        rows.append(
            "<section><h2>No diagnostic</h2>"
            "<p>This program compiles without a diagnostic, so there is no "
            "diagnostic-to-node pair to explain. The explainer text is attached "
            "only to a failure, because an explainer with no failure would point "
            "at a line that did not fail.</p></section>"
        )

    return (
        "\n".join(
            [
                "<!DOCTYPE html>",
                '<html lang="en"><head><meta charset="utf-8">',
                f"<title>Explain {escape(name)}</title>",
                "<style>"
                "body{font-family:-apple-system,Segoe UI,Roboto,sans-serif;max-width:56rem;"
                "margin:2rem auto;padding:0 1rem;color:#1b1b1b}"
                "h1{font-size:1.3rem}h2{font-size:1rem;margin-top:1.5rem}"
                ".msg{font-family:ui-monospace,Menlo,monospace;font-size:.85rem;background:#f6f6f6;"
                "padding:.4rem .6rem;border-radius:4px}.nodes{color:#444}"
                "</style></head><body>",
                f"<h1>Explanations for {escape(name)}</h1>",
                "<p>Each section pairs one diagnostic with the AST nodes on its line. "
                "Nodes without a source line are not attached.</p>",
                *rows,
                "<footer><p>Static export: generated by <code>polyglot visualizer --explain</code>; "
                "the program was checked, not run.</p></footer>",
                "</body></html>",
            ]
        )
        + "\n"
    )


# ---------------------------------------------------------------------------
# Writers
# ---------------------------------------------------------------------------


def write_svg(path, source: str, title: str = "AST"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_svg(source, title), encoding="utf-8")
    return path


def write_explain(path, source: str, name: str = "program"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_explain(source, name), encoding="utf-8")
    return path
