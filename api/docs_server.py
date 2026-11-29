"""Serve the documentation directory over loopback HTTP.

The point is a browser and a `curl`, not a web framework: `http.server` from the
standard library, bound to `127.0.0.1`, and nothing fetched from outside the
directory being served. `http.server` already refuses to resolve `..` outside
its root, and the tests assert that rather than trusting it.
"""

from __future__ import annotations

import functools
import sys
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path


def docs_root() -> Path:
    return Path(__file__).resolve().parent.parent / "docs"


def _handler(root: Path) -> type[SimpleHTTPRequestHandler]:
    class Handler(SimpleHTTPRequestHandler):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, directory=str(root), **kwargs)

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


def serve(root: Path | None = None, host: str = "127.0.0.1", port: int = 8766) -> int:
    try:
        server = make_server(root, host, port)
    except FileNotFoundError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    bound_host, bound_port = server.server_address[:2]
    print(f"serving docs from {Path(root) if root is not None else docs_root()}")
    print(f"http://{bound_host}:{bound_port}/")
    print("Ctrl-C to stop")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


def index_lines(root: Path | None = None) -> list[str]:
    """The `docs` command without `--serve`: what is in the directory."""
    directory = Path(root) if root is not None else docs_root()
    files = sorted(path.name for path in directory.glob("*.md"))
    return [f"  {name}" for name in files]
