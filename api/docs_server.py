"""Serve the documentation directory over loopback HTTP.

The point is a browser and a `curl`, not a web framework: `http.server` from the
standard library, bound to `127.0.0.1`, and nothing fetched from outside the
directory being served. `http.server` already refuses to resolve `..` outside
its root, and the tests assert that rather than trusting it.
"""

from __future__ import annotations

import functools
import html
import sys
import threading
import time
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def docs_root() -> Path:
    return Path(__file__).resolve().parent.parent / "docs"


def _handler(root: Path) -> type[SimpleHTTPRequestHandler]:
    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(root), **kwargs)

        def translate_path(self, path: str) -> str:
            from urllib.parse import unquote

            decoded = unquote(path)
            if ".." in decoded.replace("\\", "/").split("/"):
                # Refuse any attempt to leave the served directory.
                return str(Path(self.directory) / "__not_found__")
            return super().translate_path(path)

        def log_message(self, format: str, *args) -> None:
            # Requests are printed by the caller, not by every GET.
            pass

    return Handler


def make_server(
    root: Path | None = None, host: str = "127.0.0.1", port: int = 0
) -> ThreadingHTTPServer:
    directory = Path(root) if root is not None else docs_root()
    if not directory.is_dir():
        raise FileNotFoundError(f"docs directory not found: {directory}")
    handler = functools.partial(_handler(directory))
    return ThreadingHTTPServer((host, int(port)), handler)


def serve(
    root: Path | None = None,
    host: str = "127.0.0.1",
    port: int = 8766,
    *,
    open_browser: bool = False,
) -> int:
    try:
        server = make_server(root, host, port)
    except FileNotFoundError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    bound_host, bound_port = server.server_address[:2]
    print(f"serving docs from {Path(root) if root is not None else docs_root()}")
    url = f"http://{bound_host}:{bound_port}/"
    print(url)
    print("Ctrl-C to stop")
    if open_browser:
        timer = threading.Timer(0.4, lambda: webbrowser.open(url))
        timer.daemon = True
        timer.start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def _title(path: Path) -> str:
    """First markdown heading, or the file stem."""
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("# "):
            return line[2:].strip() or path.stem
    return path.stem


_INDEX_TEMPLATE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<title>{title}</title>
<style>
  body {{ font: 15px/1.6 ui-sans-serif, system-ui, sans-serif; margin: 2rem auto; max-width: 46rem; color: #0f172a; }}
  h1 {{ font-size: 1.4rem; }}
  a {{ color: #2563eb; }}
  li {{ margin: .35rem 0; }}
  footer {{ margin-top: 2rem; color: #64748b; font-size: .85rem; }}
</style></head><body>
<h1>{title}</h1>
<ul>
{items}
</ul>
<footer>Static export of {count} markdown file(s); no server required.</footer>
</body></html>
"""


def export_static(
    root: Path | None = None, out: Path | str | None = None
) -> list[Path]:
    """Write a self-contained bundle: one HTML page per doc plus an index.

    Markdown is rendered as escaped preformatted text so the bundle needs no
    JavaScript, no renderer and no network: the content is readable when the
    directory is opened from disk.
    """
    directory = Path(root) if root is not None else docs_root()
    if not directory.is_dir():
        raise FileNotFoundError(f"docs directory not found: {directory}")
    target = Path(out) if out is not None else Path("docs-export")
    target.mkdir(parents=True, exist_ok=True)
    written: list[Path] = []
    items: list[str] = []
    for source in sorted(directory.glob("*.md")):
        title = _title(source)
        body = source.read_text(encoding="utf-8", errors="replace")
        page = target / f"{source.stem}.html"
        page.write_text(
            '<!doctype html>\n<html lang="en"><head><meta charset="utf-8">'
            f"<title>{html.escape(title)}</title>"
            "<style>body{font:15px/1.6 ui-monospace,Menlo,monospace;margin:2rem auto;"
            "max-width:60rem;color:#0f172a;white-space:pre-wrap}</style></head><body>"
            f"<h1>{html.escape(title)}</h1><pre>{html.escape(body)}</pre></body></html>\n",
            encoding="utf-8",
        )
        written.append(page)
        items.append(
            f'  <li><a href="{html.escape(page.name)}">{html.escape(title)}</a></li>'
        )
    index = target / "index.html"
    index.write_text(
        _INDEX_TEMPLATE.format(
            title=html.escape(f"Polyglot docs — {directory.name}"),
            items="\n".join(items),
            count=len(written),
        ),
        encoding="utf-8",
    )
    written.append(index)
    return written


def _snapshot(directory: Path) -> dict[str, tuple[int, int]]:
    return {
        path.name: (path.stat().st_mtime_ns, path.stat().st_size)
        for path in directory.glob("*.md")
    }


def watch_listing(
    root: Path | None = None,
    *,
    interval: float = 0.5,
    max_polls: int | None = None,
    sleep=time.sleep,
) -> list[str]:
    """Print the listing once and again whenever a markdown file changes."""
    directory = Path(root) if root is not None else docs_root()
    if not directory.is_dir():
        raise FileNotFoundError(f"docs directory not found: {directory}")
    lines = [f"watching {directory} (Ctrl-C to stop)"]
    state = None
    polls = 0
    while True:
        current = _snapshot(directory)
        if current != state:
            lines.append(f"docs/ ({len(current)} markdown file(s))")
            lines.extend(f"  {name}" for name in sorted(current))
            state = current
        polls += 1
        if max_polls is not None and polls >= max_polls:
            return lines
        sleep(max(0.0, interval))


def index_lines(root: Path | None = None) -> list[str]:
    """The `docs` command without `--serve`: what is in the directory."""
    directory = Path(root) if root is not None else docs_root()
    files = sorted(path.name for path in directory.glob("*.md"))
    return [f"  {name}" for name in files]
