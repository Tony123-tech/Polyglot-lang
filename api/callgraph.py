"""Call-graph extraction and a dependency SVG for `polyglot graph` (item 25).

Layout is computed here, not by an external tool: functions are placed in
columns by their longest distance from a root, roots first. Cycles break at the
first repeated node, so a recursive call is drawn rather than looping forever.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from html import escape

from api.ast_walk import iter_nodes
from compiler.core.ast_nodes import Call, FnDecl, Ident, ImplBlock, Path

COLUMN_WIDTH = 190
ROW_HEIGHT = 64
MARGIN = 30
BOX_WIDTH = 130
BOX_HEIGHT = 34


@dataclass(frozen=True)
class Edge:
    caller: str
    callee: str
    count: int


@dataclass
class Graph:
    nodes: list[str] = field(default_factory=list)
    edges: list[Edge] = field(default_factory=list)
    external: list[str] = field(default_factory=list)

    @property
    def calls(self) -> int:
        return sum(edge.count for edge in self.edges)


def _name_of(func) -> str | None:
    if isinstance(func, Ident):
        return func.name
    if isinstance(func, Path):
        return func.segments[-1] if func.segments else None
    return None


def functions(program) -> list[FnDecl]:
    found: list[FnDecl] = []
    for item in program.items:
        if isinstance(item, FnDecl):
            found.append(item)
        elif isinstance(item, ImplBlock):
            for member in item.items:
                if isinstance(member, FnDecl):
                    found.append(member)
    return found


def build(program) -> Graph:
    declared = {fn.name for fn in functions(program)}
    counts: dict[tuple[str, str], int] = {}
    external: set[str] = set()
    for fn in functions(program):
        if fn.body is None:
            continue
        for node in iter_nodes(fn.body):
            if not isinstance(node, Call):
                continue
            callee = _name_of(node.func)
            if callee is None:
                continue
            if callee in declared:
                counts[(fn.name, callee)] = counts.get((fn.name, callee), 0) + 1
            else:
                external.add(callee)
    edges = [
        Edge(caller, callee, count)
        for (caller, callee), count in sorted(counts.items())
    ]
    nodes = sorted(declared)
    return Graph(nodes, edges, sorted(external))


def _depth(graph: Graph, node: str, seen: frozenset[str] = frozenset()) -> int:
    if node in seen:
        return 0
    parents = [edge.caller for edge in graph.edges if edge.callee == node]
    if not parents:
        return 0
    return 1 + max(_depth(graph, parent, seen | {node}) for parent in parents)


def layout(graph: Graph) -> dict[str, tuple[int, int]]:
    depths = {node: min(_depth(graph, node), len(graph.nodes)) for node in graph.nodes}
    rows: dict[int, int] = {}
    positions: dict[str, tuple[int, int]] = {}
    for node in graph.nodes:
        column = depths[node]
        row = rows.get(column, 0)
        positions[node] = (
            MARGIN + column * COLUMN_WIDTH + BOX_WIDTH // 2,
            MARGIN + row * ROW_HEIGHT + BOX_HEIGHT // 2,
        )
        rows[column] = row + 1
    return positions


def render_dot(graph: Graph, name: str = "polyglot") -> str:
    """Render the call graph as Graphviz DOT, one labelled edge per call site."""
    lines = [f'digraph "{name}" {{', "  rankdir=LR;"]
    for node in graph.nodes:
        lines.append(f'  "{node}";')
    for node in graph.external:
        lines.append(f'  "{node}" [shape=box, style=dashed];')
    for edge in graph.edges:
        label = f' [label="{edge.count}"]' if edge.count > 1 else ""
        lines.append(f'  "{edge.caller}" -> "{edge.callee}"{label};')
    lines.append("}")
    return "\n".join(lines)


def render_json(graph: Graph) -> str:
    """Render the call graph as one JSON object: nodes, external stubs, edges."""
    import json

    return json.dumps(
        {
            "nodes": list(graph.nodes),
            "external": list(graph.external),
            "calls": graph.calls,
            "edges": [
                {"caller": edge.caller, "callee": edge.callee, "count": edge.count}
                for edge in graph.edges
            ],
        }
    )


def render_text(graph: Graph) -> list[str]:
    if not graph.edges and not graph.external:
        return ["no calls between declarations"]
    lines = [f"{len(graph.nodes)} function(s), {graph.calls} call(s)"]
    for edge in graph.edges:
        suffix = f" ({edge.count}x)" if edge.count > 1 else ""
        lines.append(f"  {edge.caller} -> {edge.callee}{suffix}")
    for name in graph.external:
        lines.append(f"  external: {name}")
    return lines


def render_svg(graph: Graph, title: str = "call graph") -> str:
    positions = layout(graph)
    columns = max((pos[0] for pos in positions.values()), default=MARGIN)
    rows = max((pos[1] for pos in positions.values()), default=MARGIN)
    width = int(columns + BOX_WIDTH) + MARGIN
    height = int(rows + BOX_HEIGHT) + MARGIN + 20
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-label="{escape(title)}">',
        "<style>",
        "  .box { fill: #ffffff; stroke: #444; stroke-width: 1; }",
        "  .label { font-family: ui-monospace, Menlo, monospace; font-size: 12px; fill: #111; }",
        "  .title { font-family: sans-serif; font-size: 12px; fill: #555; }",
        "  .edge { stroke: #888; stroke-width: 1; fill: none; }",
        "</style>",
        f'<text class="title" x="{MARGIN}" y="18">{escape(title)}</text>',
        '<defs><marker id="arrow" markerWidth="8" markerHeight="8" refX="7" refY="4" orient="auto">'
        '<path d="M0,0 L8,4 L0,8 z" fill="#888"/></marker></defs>',
    ]
    for edge in graph.edges:
        start = positions[edge.caller]
        end = positions[edge.callee]
        parts.append(
            f'<line class="edge" x1="{start[0]}" y1="{start[1]}" x2="{end[0]}" '
            f'y2="{end[1]}" marker-end="url(#arrow)"/>'
        )
    for name in graph.nodes:
        x, y = positions[name]
        parts.append(
            f'<rect class="box" x="{x - BOX_WIDTH // 2}" y="{y - BOX_HEIGHT // 2}" '
            f'width="{BOX_WIDTH}" height="{BOX_HEIGHT}" rx="4"/>'
        )
        parts.append(
            f'<text class="label" x="{x}" y="{y + 4}" text-anchor="middle">{escape(name)}</text>'
        )
    parts.append("</svg>")
    return "\n".join(parts) + "\n"


def write(path, graph: Graph, title: str = "call graph"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render_svg(graph, title), encoding="utf-8")
    return path
