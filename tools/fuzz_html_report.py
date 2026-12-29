"""Browsable HTML coverage / fuzz report (item 31)."""

from __future__ import annotations

import html
from pathlib import Path


def render(
    coverage: dict, candidates: list[dict] | None = None, out: Path | None = None
) -> str:
    cands = candidates or []
    rows = "".join(
        f"<tr><td>{html.escape(str(lab))}</td><td>{'yes' if lab in set(coverage.get('hits', [])) else 'no'}</td></tr>"
        for lab in coverage.get("targets", [])
    )
    cand_rows = "".join(
        f"<tr><td>{html.escape(str(c.get('fingerprint', '')))}</td><td>{html.escape(str(c.get('kind', '')))}</td><td>{html.escape(str(c.get('detail', ''))[:80])}</td></tr>"
        for c in cands
    )
    doc = f"""<!doctype html>
<html><head><meta charset="utf-8"><title>Fuzz Report</title>
<style>body{{font-family:sans-serif}}table{{border-collapse:collapse}}td,th{{border:1px solid #ccc;padding:4px}}</style>
</head><body>
<h1>Coverage: {coverage.get("covered", 0)}/{coverage.get("total", 0)}</h1>
<table><tr><th>label</th><th>covered</th></tr>{rows}</table>
<h2>Candidates ({len(cands)})</h2>
<table><tr><th>fp</th><th>kind</th><th>detail</th></tr>{cand_rows}</table>
</body></html>"""
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(doc, encoding="utf-8")
    return doc
