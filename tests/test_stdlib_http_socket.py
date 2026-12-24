"""Tests for ``std:http_socket``, HTTP/1.1 written out by hand over bare TCP.

The module's claim is that nothing between "open a socket" and "here is the
response" is borrowed: the url split, the request line, the headers and the
reply parsing are all Polyglot. The seam underneath is ``__tcp_exchange``, which
only writes bytes and reads until the peer closes.

So the tests are in two halves, the same split as ``test_stdlib_http_urllib``:

* the pure half pins the text: how a url splits, what the request looks like,
  and what the parser does with a reply — including chunked decoding, trailer
  handling, and the malformed bodies it must refuse rather than guess at;
* the socket half runs a real server and checks the framing rule end to end —
  ``Connection: close`` means EOF marks the end of the message, a 404 is a
  response, a 302 is not followed, and a refused connection and a timeout land
  in different error variants.
"""

from __future__ import annotations

import os
import socket
import socketserver
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from backends.python.translator import compile_rust
from compiler.core.ast_nodes import FnDecl
from compiler.core.include_expander import load_program

ROOT = Path(__file__).resolve().parent.parent
STDLIB = ROOT / "stdlib"
HTTP_SOCKET_SOURCE = STDLIB / "http_socket.poly"

PUBLIC_FUNCTIONS = (
    "default_port",
    "parse_url",
    "host_header",
    "build_request",
    "split_head_body",
    "parse_status_line",
    "parse_header_block",
    "parse_reply",
    "exchange",
    "fetch",
    "socket_transport",
)

HITS: dict[str, int] = {}


class _Handler(BaseHTTPRequestHandler):
    """One route per behaviour, so a test can name what it wants."""

    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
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

    def do_GET(self):
        path = self.path.split("?")[0]
        HITS[path] = HITS.get(path, 0) + 1
        if path == "/hello":
            self._send(200, "hello over tcp")
        elif path == "/query":
            self._send(200, self.path)
        elif path == "/echo-header":
            self._send(200, self.headers.get("X-Marker", "absent"))
        elif path == "/blank-lines":
            self._send(200, "line one\n\nline three")
        elif path == "/missing":
            self._send(404, "not here")
        elif path == "/redirect":
            self._send(302, "", {"Location": "/hello"})
        elif path == "/slow":
            time.sleep(1.5)
            self._send(200, "late")
        else:
            self._send(404, "no route")


@pytest.fixture(scope="module")
def server():
    HITS.clear()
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
def dead_port():
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    port = probe.getsockname()[1]
    probe.close()
    return port


class _ChunkedHandler(socketserver.BaseRequestHandler):
    """A server that answers with chunked framing for the socket transport to decode."""

    def handle(self):
        self.request.recv(65536)
        self.request.sendall(
            b"HTTP/1.1 200 OK\r\n"
            b"Transfer-Encoding: chunked\r\n"
            b"Connection: close\r\n"
            b"\r\n"
            b"5\r\nhello\r\n0\r\n\r\n"
        )
        self.request.close()


@pytest.fixture(scope="module")
def chunked_server():
    socketserver.TCPServer.allow_reuse_address = True
    httpd = socketserver.TCPServer(("127.0.0.1", 0), _ChunkedHandler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield httpd.server_address[1]
    finally:
        httpd.shutdown()
        httpd.server_close()
        thread.join(timeout=5)


@pytest.fixture(scope="module")
def socket_namespace(tmp_path_factory):
    work = tmp_path_factory.mktemp("http_socket")
    path = work / "module.poly"
    path.write_text(
        'include!("std:http_socket");\nfn main() -> i64 { 0 }\n', encoding="utf-8"
    )
    return compile_rust(load_program(path))


# ---------------------------------------------------------------------------
# Running programs
# ---------------------------------------------------------------------------


def _run(tmp_path: Path, body: str) -> list[str]:
    path = tmp_path / "http_socket_probe.poly"
    path.write_text(
        f'include!("std:http_socket");\n\nfn main() -> i64 {{\n{body}\n    0\n}}\n',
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
    path = tmp_path / "http_socket_module.poly"
    path.write_text(
        f'include!("std:http_socket");\n\nfn main() -> i64 {{\n{body}\n    0\n}}\n',
        encoding="utf-8",
    )
    return path


# ---------------------------------------------------------------------------
# Source and public surface
# ---------------------------------------------------------------------------


def test_source_states_the_framing_contract():
    text = HTTP_SOCKET_SOURCE.read_text(encoding="utf-8")
    assert text.startswith("// std:http_socket")
    # Exactly one seam call, and it is not an HTTP client.
    assert text.count("= __tcp_exchange(") == 1
    for banned in ("import urllib", "urllib.request", "http.client", "__http_send("):
        assert banned not in text


def test_every_public_function_is_declared_exactly_once(tmp_path: Path):
    program = load_program(_program(tmp_path))
    names = [item.name for item in program.items if isinstance(item, FnDecl)]
    for name in PUBLIC_FUNCTIONS:
        assert names.count(name) == 1, name


def test_no_top_level_name_shadows_std_http(tmp_path: Path):
    both = tmp_path / "both.poly"
    both.write_text(
        'include!("std:http");\ninclude!("std:http_socket");\n\nfn main() -> i64 { 0 }\n',
        encoding="utf-8",
    )
    program = load_program(both)
    names = [item.name for item in program.items if isinstance(item, FnDecl)]
    duplicated = {name for name in names if names.count(name) > 1}
    assert duplicated == set(), duplicated


def test_python_lane_exposes_the_public_surface(tmp_path: Path):
    namespace = compile_rust(load_program(_program(tmp_path)))
    for name in PUBLIC_FUNCTIONS:
        assert callable(namespace[name]), name


# ---------------------------------------------------------------------------
# parse_url
# ---------------------------------------------------------------------------


def test_parse_url_fills_the_default_port_and_target(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    match parse_url("http://example.com") {
        Ok(parts) => {
            println!("{} {} {} {}", parts.scheme, parts.host, parts.port, parts.target);
        }
        Err(problem) => {
            println!("err {}", describe_error(problem));
        }
    }
""",
    )
    assert lines == ["http example.com 80 /"]


def test_parse_url_keeps_port_path_and_query(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    match parse_url("http://127.0.0.1:8080/a/b?x=1&y=2") {
        Ok(parts) => {
            println!("{} {} {}", parts.host, parts.port, parts.target);
        }
        Err(problem) => {
            println!("err {}", describe_error(problem));
        }
    }
""",
    )
    assert lines == ["127.0.0.1 8080 /a/b?x=1&y=2"]


@pytest.mark.parametrize(
    ("url", "expected"),
    (
        ("example.com", "invalid url: the url has no scheme: example.com"),
        ("http://", "invalid url: the url names no host"),
        ("http:///path", "invalid url: the url names no host"),
        ("http://host:abc/", "invalid url: the port is not a number: abc"),
        ("http://host:0/", "invalid url: the port is out of range: 0"),
        ("http://host:70000/", "invalid url: the port is out of range: 70000"),
    ),
)
def test_parse_url_refuses_what_it_cannot_split(
    tmp_path: Path, url: str, expected: str
):
    lines = _run(
        tmp_path,
        f"""
    match parse_url("{url}") {{
        Ok(parts) => {{
            println!("unexpected {{{{}}}}", parts.host);
        }}
        Err(problem) => {{
            println!("{{}}", describe_error(problem));
        }}
    }}
""",
    )
    assert lines == [expected]


# ---------------------------------------------------------------------------
# host_header and build_request
# ---------------------------------------------------------------------------


def test_host_header_omits_the_default_port_and_keeps_an_odd_one(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    match parse_url("http://example.com/a") {
        Ok(parts) => {
            println!("{}", host_header(parts));
        }
        Err(problem) => {
            println!("err {}", describe_error(problem));
        }
    }
    match parse_url("http://example.com:8080/a") {
        Ok(parts) => {
            println!("{}", host_header(parts));
        }
        Err(problem) => {
            println!("err {}", describe_error(problem));
        }
    }
""",
    )
    assert lines == ["example.com", "example.com:8080"]


def test_build_request_writes_the_wire_format(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    match parse_url("http://example.com:8080/a?b=1") {
        Ok(parts) => {
            let built = build_request(with_header(get(parts.target.clone()), "X-Marker", "yes"), parts);
            println!("{}", built);
        }
        Err(problem) => {
            println!("err {}", describe_error(problem));
        }
    }
""",
    )
    assert lines == [
        "GET /a?b=1 HTTP/1.1",
        "Host: example.com:8080",
        "Connection: close",
        "user-agent: polyglot-http/0.1",
        "X-Marker: yes",
        "",
        "",
    ]


def test_build_request_does_not_duplicate_host_or_connection(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    match parse_url("http://example.com/") {
        Ok(parts) => {
            let request_value = with_header(with_header(get("/"), "Host", "wrong.example"), "Connection", "keep-alive");
            println!("{}", build_request(request_value, parts));
        }
        Err(problem) => {
            println!("err {}", describe_error(problem));
        }
    }
""",
    )
    assert lines == [
        "GET / HTTP/1.1",
        "Host: example.com",
        "Connection: close",
        "user-agent: polyglot-http/0.1",
        "",
        "",
    ]


# ---------------------------------------------------------------------------
# parse_reply and the pieces it uses
# ---------------------------------------------------------------------------


def test_parse_status_line_reads_the_first_number(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    println!("{:?}", parse_status_line("HTTP/1.1 204 No Content"));
    println!("{:?}", parse_status_line("HTTP/1.0 404 Not Found"));
    println!("{:?}", parse_status_line("garbage"));
""",
    )
    assert lines == ["Some(204)", "Some(404)", "None"]


def test_parse_reply_reads_status_headers_and_body(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let payload = "HTTP/1.1 200 OK\\r\\nContent-Type: text/plain\\r\\nX-A: 1\\r\\n\\r\\nbody here";
    match parse_reply(payload) {
        Ok(response) => {
            println!("{}|{}|{}", response.status, response.headers.len(), response.body);
        }
        Err(problem) => {
            println!("err {}", describe_error(problem));
        }
    }
""",
    )
    assert lines == ["200|2|body here"]


def test_parse_reply_keeps_blank_lines_and_an_empty_body(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    match parse_reply("HTTP/1.1 200 OK\\r\\nX-A: 1\\r\\n\\r\\nline one\\r\\n\\r\\nline three") {
        Ok(response) => {
            println!("{}", response.body);
        }
        Err(problem) => {
            println!("err {}", describe_error(problem));
        }
    }
    match parse_reply("HTTP/1.1 204 No Content\\r\\n\\r\\n") {
        Ok(response) => {
            println!("[{}]", response.body);
        }
        Err(problem) => {
            println!("err {}", describe_error(problem));
        }
    }
""",
    )
    assert lines == ["line one", "", "line three", "[]"]


def test_parse_reply_decodes_a_chunked_body(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let payload = "HTTP/1.1 200 OK\\r\\nTransfer-Encoding: chunked\\r\\n\\r\\n5\\r\\nhello\\r\\n6\\r\\n world\\r\\n0\\r\\n\\r\\n";
    match parse_reply(payload) {
        Ok(response) => {
            println!("{}", response.body);
        }
        Err(problem) => {
            println!("err {}", describe_error(problem));
        }
    }
""",
    )
    assert lines == ["hello world"]


def test_a_chunked_reply_is_decoded_end_to_end(tmp_path: Path, chunked_server: int):
    lines = _run(
        tmp_path,
        f"""
    match fetch("http://127.0.0.1:{chunked_server}/chunked") {{
        Ok(response) => {{
            println!("{{}} {{}}", response.status, response.body);
        }}
        Err(problem) => {{
            println!("err {{}}", describe_error(problem));
        }}
    }}
""",
    )
    assert lines == ["200 hello"]


def test_parse_reply_refuses_a_body_without_a_header_block(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    match parse_reply("HTTP/1.1 200 OK") {
        Ok(response) => {
            println!("unexpected {}", response.status);
        }
        Err(problem) => {
            println!("{}", describe_error(problem));
        }
    }
    match parse_reply("nonsense\\r\\n\\r\\n") {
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
        "bad response: the reply has no header block",
        "bad response: the status line carries no status: nonsense",
    ]


# ---------------------------------------------------------------------------
# Chunked decoding properties
# ---------------------------------------------------------------------------

CHUNKED_HEAD = "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"


def _encode_chunked(
    payload: str,
    sizes: list[int],
    *,
    extension: bool = False,
    trailers: tuple[str, ...] = (),
) -> str:
    parts: list[str] = []
    position = 0
    for index, size in enumerate(sizes):
        chunk = payload[position : position + size]
        position += len(chunk)
        suffix = f";ext={index}" if extension else ""
        parts.append(f"{len(chunk):X}{suffix}\r\n{chunk}\r\n")
    assert position == len(payload)
    parts.append("0\r\n")
    for trailer in trailers:
        parts.append(f"{trailer}\r\n")
    parts.append("\r\n")
    return "".join(parts)


def _chunk_error(namespace, payload: str) -> str:
    result = namespace["parse_reply"](payload)
    assert result.is_err(), f"expected an error for {payload!r}"
    return namespace["describe_error"](result.unwrap_err())


@pytest.mark.parametrize(
    ("payload", "sizes"),
    [
        ("", []),
        ("a", [1]),
        ("hello", [1, 1, 1, 1, 1]),
        ("hello world", [5, 6]),
        ("chunked body works", [2, 3, 4, 5, 4]),
        ("0123456789abcdef", [10, 6]),
    ],
)
@pytest.mark.parametrize("extension", [False, True])
def test_chunked_property_round_trips_any_chunk_split(
    socket_namespace, payload: str, sizes: list[int], extension: bool
) -> None:
    encoded = _encode_chunked(payload, sizes, extension=extension)
    result = socket_namespace["parse_reply"](CHUNKED_HEAD + encoded)
    assert result.is_ok(), result.unwrap_err()
    assert result.unwrap().body == payload


def test_chunked_property_accepts_trailers_and_uppercase_hex(socket_namespace) -> None:
    encoded = _encode_chunked(
        "hello", [2, 3], extension=True, trailers=("X-A: 1", "X-B: two")
    )
    result = socket_namespace["parse_reply"](CHUNKED_HEAD + encoded)
    assert result.is_ok(), result.unwrap_err()
    assert result.unwrap().body == "hello"


@pytest.mark.parametrize(
    ("payload", "sizes"),
    [
        ("", []),
        ("hello", [2, 3]),
        ("hello world", [5, 6]),
        ("0123456789abcdef", [10, 6]),
    ],
)
def test_chunked_property_every_truncated_body_is_refused(
    socket_namespace, payload: str, sizes: list[int]
) -> None:
    encoded = _encode_chunked(payload, sizes)
    for cut in range(len(encoded)):
        result = socket_namespace["parse_reply"](CHUNKED_HEAD + encoded[:cut])
        assert result.is_err(), (cut, encoded[:cut])


@pytest.mark.parametrize("trailers", [(), ("X-A: 1",), ("X-A: 1", "X-B: two")])
def test_chunked_property_truncated_trailers_are_refused(
    socket_namespace, trailers: tuple[str, ...]
) -> None:
    encoded = _encode_chunked("hi", [2], trailers=trailers)
    message = _chunk_error(socket_namespace, CHUNKED_HEAD + encoded[:-2])
    assert message.startswith("bad response: the chunked trailers")


@pytest.mark.parametrize(
    "line", ["zz", "g1", "-1", "0x10", " 5", "5 ", "1.0", ";ext", "", "+5"]
)
def test_chunked_property_invalid_hex_size_lines_are_refused(
    socket_namespace, line: str
) -> None:
    payload = CHUNKED_HEAD + f"{line}\r\nhello\r\n0\r\n\r\n"
    message = _chunk_error(socket_namespace, payload)
    assert message.startswith("bad response: invalid chunk size line")


@pytest.mark.parametrize(
    "headers",
    [
        "Content-Length: 5\r\nTransfer-Encoding: chunked\r\n",
        "Transfer-Encoding: chunked\r\nContent-Length: 5\r\n",
        "content-length: 0\r\nTransfer-Encoding: CHUNKED\r\n",
        "Content-Length: 5\r\nTransfer-Encoding: gzip, chunked\r\n",
    ],
)
def test_chunked_with_content_length_is_refused(socket_namespace, headers: str) -> None:
    payload = "HTTP/1.1 200 OK\r\n" + headers + "\r\n5\r\nhello\r\n0\r\n\r\n"
    message = _chunk_error(socket_namespace, payload)
    assert "both Content-Length and chunked transfer encoding" in message


# ---------------------------------------------------------------------------
# Real sockets
# ---------------------------------------------------------------------------


def test_fetch_reads_a_real_response(tmp_path: Path, server: str):
    lines = _run(
        tmp_path,
        f"""
    match fetch("{server}/hello") {{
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
    assert lines == ["200", "hello over tcp", "true"]


def test_the_query_string_reaches_the_server(tmp_path: Path, server: str):
    lines = _run(
        tmp_path,
        f"""
    match fetch("{server}/query?a=1&b=2") {{
        Ok(response) => {{
            println!("{{}}", response.body);
        }}
        Err(problem) => {{
            println!("err {{}}", describe_error(problem));
        }}
    }}
""",
    )
    assert lines == ["/query?a=1&b=2"]


def test_a_caller_header_reaches_the_server(tmp_path: Path, server: str):
    lines = _run(
        tmp_path,
        f"""
    match exchange(with_header(get("{server}/echo-header"), "X-Marker", "poly")) {{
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


def test_a_body_with_blank_lines_survives_eof_framing(tmp_path: Path, server: str):
    lines = _run(
        tmp_path,
        f"""
    match fetch("{server}/blank-lines") {{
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


def test_a_404_is_a_response(tmp_path: Path, server: str):
    lines = _run(
        tmp_path,
        f"""
    match fetch("{server}/missing") {{
        Ok(response) => {{
            println!("{{}}", response.status);
            println!("{{}}", response.body);
            println!("{{}}", status_class(response.status));
        }}
        Err(problem) => {{
            println!("err {{}}", describe_error(problem));
        }}
    }}
""",
    )
    assert lines == ["404", "not here", "4xx"]


def test_a_302_is_not_followed(tmp_path: Path, server: str):
    lines = _run(
        tmp_path,
        f"""
    match fetch("{server}/redirect") {{
        Ok(response) => {{
            println!("{{}}", response.status);
            println!("{{}}", header(response, "Location"));
        }}
        Err(problem) => {{
            println!("err {{}}", describe_error(problem));
        }}
    }}
""",
    )
    assert lines == ["302", "Some('/hello')"]


def test_a_refused_connection_is_a_transport_error(tmp_path: Path, dead_port: int):
    lines = _run(
        tmp_path,
        f"""
    match fetch("http://127.0.0.1:{dead_port}/nothing") {{
        Ok(response) => {{
            println!("unexpected {{}}", response.status);
        }}
        Err(problem) => {{
            println!("{{}}", should_retry(problem));
        }}
    }}
""",
    )
    assert lines == ["true"]


def test_a_silent_server_times_out(tmp_path: Path, server: str):
    lines = _run(
        tmp_path,
        f"""
    match exchange(with_timeout(get("{server}/slow"), 200)) {{
        Ok(response) => {{
            println!("unexpected {{}}", response.status);
        }}
        Err(problem) => {{
            println!("{{}}", describe_error(problem));
        }}
    }}
""",
    )
    assert lines == ["the request timed out"]


def test_https_is_refused_before_a_socket_is_opened(tmp_path: Path, dead_port: int):
    lines = _run(
        tmp_path,
        f"""
    match fetch("https://127.0.0.1:{dead_port}/") {{
        Ok(response) => {{
            println!("unexpected {{}}", response.status);
        }}
        Err(problem) => {{
            println!("{{}}", describe_error(problem));
        }}
    }}
""",
    )
    assert lines == [
        "invalid request: the socket transport speaks plain http only: https needs a tls seam"
    ]


def test_post_is_refused_by_name(tmp_path: Path, server: str):
    lines = _run(
        tmp_path,
        f"""
    match exchange(post("{server}/hello", "body")) {{
        Ok(response) => {{
            println!("unexpected {{}}", response.status);
        }}
        Err(problem) => {{
            println!("{{}}", describe_error(problem));
        }}
    }}
""",
    )
    assert lines == ["invalid request: the socket transport only speaks GET, not POST"]


def test_socket_transport_fits_the_parameter_std_http_asks_for(
    tmp_path: Path, server: str
):
    lines = _run(
        tmp_path,
        f"""
    match send(get("{server}/hello"), socket_transport) {{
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
    assert lines == ["200", "hello over tcp"]
