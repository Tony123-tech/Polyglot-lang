"""AST diff animation page (item 39).

The existing visualizer is a two-thousand-line editor UI served over HTTP; adding
a drag-and-drop editor to it was reported as a rewrite (item 27). An animation
is smaller and does not need that UI: two declaration columns, changed
declarations marked, and a play button that reveals them one at a time.

What moves: the highlight, one declaration per step. What does not: the
declarations themselves, because a browser is not going to re-layout a language
tree truthfully without a semantic editor behind it. The page says that in its
own footer.
"""

from __future__ import annotations

from dataclasses import dataclass
from html import escape

from api.astdiff import declarations, diff_programs
from compiler.core.lexer import lex
from compiler.core.parser import parse

HEAD = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>AST diff</title>
<style>
  body { font-family: -apple-system, "Segoe UI", Roboto, sans-serif; margin: 2rem auto; max-width: 64rem; color: #1b1b1b; }
  h1 { font-size: 1.4rem; margin-bottom: .25rem; }
  .lede { color: #555; margin-bottom: 1.5rem; }
  .bar { margin-bottom: 1.5rem; }
  button { font: inherit; padding: .35rem .9rem; border: 1px solid #999; background: #fff; border-radius: 4px; cursor: pointer; }
  button:disabled { color: #999; border-color: #ccc; cursor: default; }
  .cols { display: grid; grid-template-columns: 1fr 1fr; gap: 1.5rem; }
  .col h2 { font-size: 1rem; border-bottom: 1px solid #ddd; padding-bottom: .35rem; }
  .node { border: 1px solid #e2e2e2; border-radius: 4px; padding: .5rem .6rem; margin-bottom: .5rem; font-family: ui-monospace, Menlo, monospace; font-size: .82rem; }
  .node.changed { border-color: #b06a00; background: #fff8ec; }
  .node.removed { border-color: #b03030; background: #fdf2f2; }
  .node.added { border-color: #2f7d32; background: #f1f8f1; }
  .node.hit { box-shadow: 0 0 0 2px #b06a00; background: #ffe9c7; transition: background .25s, box-shadow .25s; }
  .sig { font-weight: 600; }
  .meta { color: #666; font-size: .75rem; margin-top: .2rem; }
  footer { margin-top: 2.5rem; color: #666; font-size: .8rem; }
</style>
</head>
<body>
"""

SCRIPT = """
<script>
  const steps = Array.from(document.querySelectorAll('.node.changed'));
  let index = 0;
  const button = document.getElementById('play');
  const counter = document.getElementById('counter');
  function reset() {
    for (const node of steps) node.classList.remove('hit');
    index = 0;
    counter.textContent = '0 / ' + steps.length;
  }
  function tick() {
    if (index > 0) steps[index - 1].classList.remove('hit');
    if (index >= steps.length) {
      button.disabled = true;
      return;
    }
    steps[index].classList.add('hit');
    steps[index].scrollIntoView({block: 'center', behavior: 'smooth'});
    index += 1;
    counter.textContent = index + ' / ' + steps.length;
  }
  button.addEventListener('click', () => {
    if (index >= steps.length) reset();
    button.disabled = false;
    tick();
  });
  reset();
</script>
"""


@dataclass(frozen=True)
class Card:
    name: str
    signature: str
    meta: str
    state: str  # same | changed | added | removed


def _cards(source: str) -> list[Card]:
    program = parse(lex(source))
    table = declarations(program)
    out: list[Card] = []
    for _key, decl in sorted(table.items()):
        meta = f"{decl.kind}"
        if decl.body_size is not None:
            meta += f" · {decl.body_size} AST nodes"
        if decl.params:
            meta += " · params: " + ", ".join(decl.params)
        if decl.kind == "function":
            signature = f"fn {decl.name}({', '.join(decl.params)}) -> {decl.ret}"
        elif decl.kind == "constant":
            signature = f"{decl.name}: {decl.ret}"
        else:
            signature = decl.name
        out.append(Card(decl.name, signature, meta, "same"))
    return out


def build(
    before: str, after: str, before_name: str = "before", after_name: str = "after"
) -> str:
    old_program = parse(lex(before))
    new_program = parse(lex(after))
    changes = diff_programs(old_program, new_program)
    changed = {change.name for change in changes}
    removed = {change.name for change in changes if change.detail == "removed"}
    added = {change.name for change in changes if change.detail == "added"}

    def render(cards: list[Card], label: str, side: str) -> list[str]:
        lines = [f'<div class="col"><h2>{escape(label)}</h2>']
        for card in cards:
            state = "same"
            if card.name in changed:
                if side == "old" and card.name in removed:
                    state = "removed"
                elif side == "new" and card.name in added:
                    state = "changed added"
                else:
                    state = "changed"
            lines.append(
                f'<div class="node {state}" data-name="{escape(card.name)}">'
                f'<div class="sig">{escape(card.signature)}</div>'
                f'<div class="meta">{escape(card.meta)}</div></div>'
            )
        lines.append("</div>")
        return lines

    parts = [HEAD, "<h1>AST diff</h1>"]
    parts.append(
        f'<p class="lede">{len(changes)} semantic change(s) between '
        f"<code>{escape(before_name)}</code> and <code>{escape(after_name)}</code>. "
        "Orange marks a declaration whose shape or body changed; red a removal.</p>"
    )
    parts.append(
        '<div class="bar"><button id="play">Play changes</button> <span id="counter">0 / 0</span></div>'
    )
    parts.append('<div class="cols">')
    parts.extend(render(_cards(before), before_name, "old"))
    parts.extend(render(_cards(after), after_name, "new"))
    parts.append("</div>")
    parts.append(
        "<footer>The animation highlights declarations one at a time. It does not re-layout the "
        "tree, because a truthful re-layout needs a semantic editor; comments and formatting are "
        "not compared. Generated by <code>polyglot diff --animate</code>.</footer>"
    )
    parts.append(SCRIPT)
    parts.append("</body>\n</html>\n")
    return "\n".join(parts)


def write(
    path,
    before: str,
    after: str,
    before_name: str = "before",
    after_name: str = "after",
):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(build(before, after, before_name, after_name), encoding="utf-8")
    return path
