"""Tests for ``std:http_urllib``, the reference lane's real transport.

Unlike the ``std:http`` tests, these do open sockets: the whole point of this
module is that a request actually leaves the process. Each test starts a real
``http.server`` on an ephemeral port in a background thread inside this process,
runs a Polyglot program that talks to it, and reads the program's stdout.

The two halves are deliberately tested apart:

* ``parse_envelope`` is pure, so the envelope's grammar — status line, header
  block, blank separator, and a body that may itself contain blank lines — is
  pinned without any network at all;
* ``send_request`` is exercised against the live server for what only a real
  socket can show: that a 404 comes back as a response rather than an error,
  that a 302 is returned rather than followed, and that a refused connection and
  a timeout land in different ``HttpError`` variants.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from backends.python.translator import compile_rust
from compiler.core.ast_nodes import FnDecl
from compiler.core.include_expander import load_program

ROOT = Path(__file__).resolve().parent.parent
STDLIB = ROOT / "stdlib"
HTTP_URLLIB_SOURCE = STDLIB / "http_urllib.poly"

PUBLIC_FUNCTIONS = (
    "parse_envelope",
    "send_request",
    "transport",
    "send_request_with_retry",
)


# ---------------------------------------------------------------------------
# The server
# ---------------------------------------------------------------------------

# Paths the handler answers, chosen so each test can name the behaviour it wants
# rather than describing a scenario in prose.
HANDLER_HITS: dict[str, int] = {}


class _Handler(BaseHTTPRequestHandler):
    """A tiny routing server. Each path is one behaviour under test."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *args):  # keep pytest output clean
        pass

    def _send(self, status: int, body: str, headers: dict[str, str] | None = None):
        payload = body.encode("utf-8")
        self.send_response(status)
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(payload)

    def _route(self, method: str):
        key = f"{method} {self.path.split('?')[0]}"
        HANDLER_HITS[key] = HANDLER_HITS.get(key, 0) + 1
        hits = HANDLER_HITS[key]
        path = self.path.split("?")[0]
        if path == "/hello":
            self._send(200, "hello polyglot")
        elif path == "/echo-header":
            marker = self.headers.get("X-Marker", "absent")
            self._send(200, marker)
        elif path == "/echo-body":
            length = int(self.headers.get("Content-Length", "0"))
            received = self.rfile.read(length).decode("utf-8") if length else ""
            self._send(200, received)
        elif path == "/blank-lines":
            self._send(200, "line one\n\nline three")
        elif path == "/missing":
            self._send(404, "not here")
        elif path == "/redirect":
            self._send(302, "", {"Location": "/hello"})
        elif path == "/slow":
            # Longer than the timeout the test asks for, shorter than the
            # patience of a failing build.
            threading.Event().wait(1.5)
            self._send(200, "late")
        elif path == "/flaky":
            if hits < 3:
                self._send(500, "try again")
            else:
                self._send(200, "settled")
        elif path == "/always-500":
            self._send(500, "still broken")
        else:
            self._send(404, "no route")

    def do_GET(self):
        self._route("GET")

    def do_POST(self):
        self._route("POST")

    def do_PUT(self):
        self._route("PUT")

    def do_DELETE(self):
        self._route("DELETE")


@pytest.fixture(scope="module")
def server():
    HANDLER_HITS.clear()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}"
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


@pytest.fixture(scope="module")
def dead_url():
    """A port that nothing listens on, for the transport-failure case."""
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return f"http://127.0.0.1:{port}/nothing"


# ---------------------------------------------------------------------------
# Running programs
# ---------------------------------------------------------------------------


def _run(tmp_path: Path, body: str) -> list[str]:
    path = tmp_path / "http_urllib_probe.poly"
    path.write_text(
        f'include!("std:http_urllib");\n\nfn main() -> i64 {{\n{body}\n    0\n}}\n',
        encoding="utf-8",
    )
    env = os.environ.copy()
    pythonpath = str(ROOT)
    if env.get("PYTHONPATH"):
        pythonpath += os.pathsep + env["PYTHONPATH"]
    env["PYTHONPATH"] = pythonpath
    done = subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(path)],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    if lines and lines[-1].strip() == "0":
        lines.pop()
    return lines


def _program(tmp_path: Path, body: str = ""):
    path = tmp_path / "http_urllib_module.poly"
    path.write_text(
        f'include!("std:http_urllib");\n\nfn main() -> i64 {{\n{body}\n    0\n}}\n',
        encoding="utf-8",
    )
    return path


# ---------------------------------------------------------------------------
# Source and public surface
# ---------------------------------------------------------------------------


def test_source_is_explicit_about_being_one_lane():
    text = HTTP_URLLIB_SOURCE.read_text(encoding="utf-8")
    assert text.startswith("// std:http_urllib")
    # The seam is the only network primitive, and it is called exactly once.
    assert text.count("__http_send(") == 1
    # No second way out of the process: a module that opened its own socket
    # would have to name one of these.
    for banned in ("import socket", "socket.socket", "http.client", "urlopen"):
        assert banned not in text


def test_every_public_function_is_declared_exactly_once(tmp_path: Path):
    program = load_program(_program(tmp_path))
    names = [item.name for item in program.items if isinstance(item, FnDecl)]
    for name in PUBLIC_FUNCTIONS:
        assert names.count(name) == 1, name


def test_no_top_level_name_shadows_std_http(tmp_path: Path):
    """An include merges top-level names, so a clash would quietly rebind."""
    from compiler.core.include_expander import load_program as load

    both = tmp_path / "both.poly"
    both.write_text(
        'include!("std:http");\ninclude!("std:http_urllib");\n\nfn main() -> i64 { 0 }\n',
        encoding="utf-8",
    )
    program = load(both)
    names = [item.name for item in program.items if isinstance(item, FnDecl)]
    duplicated = {name for name in names if names.count(name) > 1}
    assert duplicated == set(), duplicated


def test_python_lane_exposes_the_public_surface(tmp_path: Path):
    namespace = compile_rust(load_program(_program(tmp_path)))
    for name in PUBLIC_FUNCTIONS:
        assert callable(namespace[name]), name


# ---------------------------------------------------------------------------
# parse_envelope — the grammar, with no socket involved
# ---------------------------------------------------------------------------


def test_parse_envelope_reads_status_headers_and_body(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let payload = "200 OK\\nContent-Type: text/plain\\nX-A: 1\\n\\nbody here";
    match parse_envelope(payload) {
        Ok(response) => {
            println!("{}", response.status);
            println!("{}", response.headers.len());
            println!("{}", response.body);
            match content_type(response.clone()) {
                Some(kind) => {
                    println!("{}", kind);
                }
                None => {
                    println!("no content type");
                }
            }
        }
        Err(problem) => {
            println!("err {}", describe_error(problem));
        }
    }
""",
    )
    assert lines == ["200", "2", "body here", "text/plain"]


def test_parse_envelope_keeps_blank_lines_inside_the_body(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let payload = "200 OK\\n\\nline one\\n\\nline three";
    match parse_envelope(payload) {
        Ok(response) => {
            println!("{}", response.body);
        }
        Err(problem) => {
            println!("err {}", describe_error(problem));
        }
    }
""",
    )
    assert lines == ["line one", "", "line three"]


def test_parse_envelope_accepts_an_empty_body(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let payload = "204 No Content\\nServer: x\\n\\n";
    match parse_envelope(payload) {
        Ok(response) => {
            println!("{}|{}|", response.status, response.body);
        }
        Err(problem) => {
            println!("err {}", describe_error(problem));
        }
    }
""",
    )
    assert lines == ["204||"]


def test_parse_envelope_rejects_a_payload_with_no_header_block(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let payload = "200 OK";
    match parse_envelope(payload) {
        Ok(response) => {
            println!("unexpected {}", response.status);
        }
        Err(problem) => {
            println!("{}", describe_error(problem));
        }
    }
""",
    )
    assert lines == ["bad response: the transport payload has no header block"]


def test_parse_envelope_rejects_a_status_line_without_a_status(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let payload = "HTTP/1.1 200 OK\\n\\nbody";
    match parse_envelope(payload) {
        Ok(response) => {
            println!("unexpected {}", response.status);
        }
        Err(problem) => {
            println!("{}", describe_error(problem));
        }
    }
""",
    )
    assert lines == ["bad response: the status line carries no status: HTTP/1.1 200 OK"]


def test_parse_envelope_rejects_an_empty_payload(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    match parse_envelope("") {
        Ok(response) => {
            println!("unexpected {}", response.status);
        }
        Err(problem) => {
            println!("{}", describe_error(problem));
        }
    }
""",
    )
    assert lines == ["bad response: the transport returned nothing"]


# ---------------------------------------------------------------------------
# send_request — against a real socket
# ---------------------------------------------------------------------------


def test_get_returns_status_body_and_headers(tmp_path: Path, server: str):
    lines = _run(
        tmp_path,
        f"""
    match send_request(get("{server}/hello")) {{
        Ok(response) => {{
            println!("{{}}", response.status);
            println!("{{}}", response.body);
            println!("{{}}", is_success(response.status));
        }}
        Err(problem) => {{
            println!("err {{}}", describe_error(problem));
        }}
    }}
""",
    )
    assert lines == ["200", "hello polyglot", "true"]


def test_a_body_with_blank_lines_survives_the_round_trip(tmp_path: Path, server: str):
    lines = _run(
        tmp_path,
        f"""
    match send_request(get("{server}/blank-lines")) {{
        Ok(response) => {{
            println!("{{}}", response.body);
        }}
        Err(problem) => {{
            println!("err {{}}", describe_error(problem));
        }}
    }}
""",
    )
    assert lines == ["line one", "", "line three"]


def test_request_headers_are_sent(tmp_path: Path, server: str):
    lines = _run(
        tmp_path,
        f"""
    let request_value = with_header(get("{server}/echo-header"), "X-Marker", "poly");
    match send_request(request_value) {{
        Ok(response) => {{
            println!("{{}}", response.body);
        }}
        Err(problem) => {{
            println!("err {{}}", describe_error(problem));
        }}
    }}
""",
    )
    assert lines == ["poly"]


def test_post_body_is_sent(tmp_path: Path, server: str):
    lines = _run(
        tmp_path,
        f"""
    let request_value = with_json_body(post("{server}/echo-body", "{{}}"), "{{\\"a\\":1}}");
    match send_request(request_value) {{
        Ok(response) => {{
            println!("{{}}", response.body);
        }}
        Err(problem) => {{
            println!("err {{}}", describe_error(problem));
        }}
    }}
""",
    )
    assert lines == ['{"a":1}']


def test_a_404_is_a_response_not_an_error(tmp_path: Path, server: str):
    lines = _run(
        tmp_path,
        f"""
    match send_request(get("{server}/missing")) {{
        Ok(response) => {{
            println!("{{}}", response.status);
            println!("{{}}", response.body);
            println!("{{}}", status_class(response.status));
            println!("{{}}", is_retryable_status(response.status));
        }}
        Err(problem) => {{
            println!("err {{}}", describe_error(problem));
        }}
    }}
""",
    )
    assert lines == ["404", "not here", "4xx", "false"]


def test_a_302_is_returned_not_followed(tmp_path: Path, server: str):
    lines = _run(
        tmp_path,
        f"""
    match send_request(get("{server}/redirect")) {{
        Ok(response) => {{
            println!("{{}}", response.status);
            println!("{{}}", is_redirect(response.status));
            match header(response, "Location") {{
                Some(target) => {{
                    println!("{{}}", target);
                }}
                None => {{
                    println!("no location");
                }}
            }}
        }}
        Err(problem) => {{
            println!("err {{}}", describe_error(problem));
        }}
    }}
""",
    )
    assert lines == ["302", "true", "/hello"]


def test_a_timeout_is_its_own_error(tmp_path: Path, server: str):
    lines = _run(
        tmp_path,
        f"""
    let request_value = with_timeout(get("{server}/slow"), 200);
    match send_request(request_value) {{
        Ok(response) => {{
            println!("unexpected {{}}", response.status);
        }}
        Err(problem) => {{
            println!("{{}}", describe_error(problem));
            println!("{{}}", should_retry(problem));
        }}
    }}
""",
    )
    assert lines[0] == "the request timed out"
    assert lines[1] == "true"


def test_a_refused_connection_is_a_transport_error(tmp_path: Path, dead_url: str):
    lines = _run(
        tmp_path,
        f"""
    match send_request(get("{dead_url}")) {{
        Ok(response) => {{
            println!("unexpected {{}}", response.status);
        }}
        Err(problem) => {{
            println!("{{}}", should_retry(problem));
            println!("{{}}", describe_error(problem));
        }}
    }}
""",
    )
    assert lines[0] == "true"
    assert lines[1].startswith("transport: ")


def test_an_invalid_request_never_reaches_the_network(tmp_path: Path, server: str):
    lines = _run(
        tmp_path,
        """
    match send_request(get("ftp://127.0.0.1/x")) {
        Ok(response) => {
            println!("unexpected {}", response.status);
        }
        Err(problem) => {
            println!("{}", describe_error(problem));
        }
    }
""",
    )
    assert lines == [
        "invalid url: only http and https urls are supported: ftp://127.0.0.1/x"
    ]


# ---------------------------------------------------------------------------
# send_request_with_retry — the policy, now with a real transport under it
# ---------------------------------------------------------------------------


def test_retry_recovers_from_a_5xx(tmp_path: Path, server: str):
    HANDLER_HITS.pop("GET /flaky", None)
    lines = _run(
        tmp_path,
        f"""
    match send_request_with_retry(get("{server}/flaky"), 4) {{
        Ok(response) => {{
            println!("{{}}", response.status);
            println!("{{}}", response.body);
        }}
        Err(problem) => {{
            println!("err {{}}", describe_error(problem));
        }}
    }}
""",
    )
    assert lines == ["200", "settled"]
    assert HANDLER_HITS["GET /flaky"] == 3


def test_retry_gives_up_and_returns_the_last_response(tmp_path: Path, server: str):
    HANDLER_HITS.pop("GET /always-500", None)
    lines = _run(
        tmp_path,
        f"""
    match send_request_with_retry(get("{server}/always-500"), 3) {{
        Ok(response) => {{
            println!("{{}}", response.status);
        }}
        Err(problem) => {{
            println!("err {{}}", describe_error(problem));
        }}
    }}
""",
    )
    assert lines == ["500"]
    assert HANDLER_HITS["GET /always-500"] == 3


def test_retry_does_not_repeat_a_client_error(tmp_path: Path, server: str):
    HANDLER_HITS.pop("GET /missing", None)
    lines = _run(
        tmp_path,
        f"""
    match send_request_with_retry(get("{server}/missing"), 3) {{
        Ok(response) => {{
            println!("{{}}", response.status);
        }}
        Err(problem) => {{
            println!("err {{}}", describe_error(problem));
        }}
    }}
""",
    )
    assert lines == ["404"]
    assert HANDLER_HITS["GET /missing"] == 1


def test_a_transport_value_fits_the_parameter_std_http_asks_for(
    tmp_path: Path, server: str
):
    """`std:http`'s `send` takes a transport; `transport` must slot into it."""
    lines = _run(
        tmp_path,
        f"""
    match send(get("{server}/hello"), transport) {{
        Ok(response) => {{
            println!("{{}}", response.status);
            println!("{{}}", response.body);
        }}
        Err(problem) => {{
            println!("err {{}}", describe_error(problem));
        }}
    }}
""",
    )
    assert lines == ["200", "hello polyglot"]
