"""Tests for ``std:http_client``, the GET that rides on ``std:http_core``.

Two halves. The first half is pure: url parsing, the head that is built from it,
and ``reply_from_text`` over a recorded response — none of it opens a socket. The
second half is a real localhost server on an ephemeral port, because the one
thing a sans-IO parser cannot prove by itself is that the socket loop feeds it
correctly: a body split across reads, a chunked body, a close-delimited body, and
a timeout are all decided by the receive loop, not by the parser.
"""

from __future__ import annotations

import contextlib
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _run(tmp_path: Path, body: str, include: str = "std:http_client") -> list[str]:
    path = tmp_path / "client_probe.poly"
    path.write_text(
        f'include!("{include}");\n\nfn main() -> i64 {{\n{body}\n    0\n}}\n',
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
        timeout=120,
    )
    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    if lines and lines[-1].strip() == "0":
        lines.pop()
    return lines


# ---------------------------------------------------------------------------
# A localhost server with canned responses
# ---------------------------------------------------------------------------

ROUTES = {
    "/ok": (b"HTTP/1.1 200 OK\r\nContent-Length: 5\r\nX-Trace: abc\r\n\r\nhello"),
    "/chunked": (
        b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
        b"3\r\nfoo\r\n3\r\nbar\r\n0\r\nX-Sum: 6\r\n\r\n"
    ),
    "/close": b"HTTP/1.1 200 OK\r\n\r\nbody-until-close",
    "/404": b"HTTP/1.1 404 Not Found\r\nContent-Length: 4\r\n\r\nnope",
    "/redirect": (b"HTTP/1.1 302 Found\r\nLocation: /ok\r\nContent-Length: 0\r\n\r\n"),
    "/two": (
        b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nhi"
        b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nbye"
    ),
}


class _Server:
    """A one-request-per-connection server that answers from ``ROUTES``."""

    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(8)
        self.port = self.sock.getsockname()[1]
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._serve, daemon=True)
        self.requests: list[bytes] = []

    def _serve(self) -> None:
        self.sock.settimeout(0.2)
        while not self.stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except (TimeoutError, OSError):
                continue
            threading.Thread(target=self._one, args=(conn,), daemon=True).start()

    def _one(self, conn: socket.socket) -> None:
        with conn:
            conn.settimeout(2.0)
            request = b""
            while b"\r\n\r\n" not in request:
                piece = conn.recv(4096)
                if not piece:
                    return
                request += piece
            self.requests.append(request)
            path = request.split(b" ")[1].decode("ascii", "replace")
            if path == "/echo":
                head, _, rest = request.partition(b"\r\n\r\n")
                length = 0
                for line in head.split(b"\r\n"):
                    if line.lower().startswith(b"content-length:"):
                        length = int(line.split(b":")[1])
                body = rest
                while len(body) < length:
                    more = conn.recv(4096)
                    if not more:
                        break
                    body += more
                body = body[:length]
                reply = (
                    b"HTTP/1.1 200 OK\r\nContent-Length: "
                    + str(len(body)).encode()
                    + b"\r\n\r\n"
                    + body
                )
                conn.sendall(reply)
                with contextlib.suppress(OSError):
                    conn.shutdown(socket.SHUT_WR)
                return
            if path.startswith("/slow"):
                time.sleep(0.8)
                conn.sendall(ROUTES["/ok"])
                return
            payload = ROUTES.get(path)
            if payload is None:
                payload = b"HTTP/1.1 404 Not Found\r\nContent-Length: 0\r\n\r\n"
            # Send in two pieces, so a reply that arrives mid-header is covered.
            half = len(payload) // 2
            conn.sendall(payload[:half])
            time.sleep(0.01)
            conn.sendall(payload[half:])
            with contextlib.suppress(OSError):
                conn.shutdown(socket.SHUT_WR)

    def url(self, path: str) -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def close(self) -> None:
        self.stop.set()
        self.thread.join(timeout=3)
        self.sock.close()


@pytest.fixture()
def server():
    running = _Server()
    running.thread.start()
    try:
        yield running
    finally:
        running.close()


# ---------------------------------------------------------------------------
# Url parsing and request shaping, no socket
# ---------------------------------------------------------------------------


def test_url_is_split_into_host_port_target(tmp_path: Path):
    lines = _run(
        tmp_path,
        '    let ep = http_client::parse_url("http://example.com:8080/a/b?x=1#frag".to_string());\n'
        '    println!("{} {} {}", ep.host, ep.port, ep.target);',
    )
    assert lines == ["example.com 8080 /a/b?x=1"]


def test_url_defaults(tmp_path: Path):
    lines = _run(
        tmp_path,
        '    let ep = http_client::parse_url("http://example.com".to_string());\n'
        '    println!("{} {} {}", ep.host, ep.port, ep.target);',
    )
    assert lines == ["example.com 80 /"]


def test_query_only_url_keeps_the_slash(tmp_path: Path):
    lines = _run(
        tmp_path,
        '    let ep = http_client::parse_url("http://example.com?q=1".to_string());\n'
        '    println!("{}", ep.target);',
    )
    assert lines == ["/?q=1"]


@pytest.mark.parametrize(
    "url, fragment",
    [
        ("https://example.com/", "TLS"),
        ("ftp://example.com/", "unsupported scheme"),
        ("http://user:pw@example.com/", "userinfo"),
        ("example.com/", "no scheme"),
        ("http:///path", "no host"),
        ("http://example.com:99999/", "bad port"),
    ],
)
def test_bad_urls_are_refused_by_name(tmp_path: Path, url: str, fragment: str):
    lines = _run(
        tmp_path,
        f'    println!("{{}}", http_client::parse_url("{url}".to_string()).problem);',
    )
    assert fragment in lines[0]


def test_get_head_carries_host_and_close(tmp_path: Path):
    lines = _run(
        tmp_path,
        '    let ep = http_client::parse_url("http://example.com:8080/x".to_string());\n'
        '    println!("{}", http_client::get_head(ep).replace("\\r\\n".to_string(), "|".to_string()));',
    )
    assert lines[0] == (
        "GET /x HTTP/1.1|Host: example.com:8080|User-Agent: polyglot-http/0.1|"
        "Accept: */*|Connection: close||"
    )


def test_error_kind_is_stable(tmp_path: Path):
    lines = _run(
        tmp_path,
        '    println!("{}", http_client::error_kind("timeout".to_string()));\n'
        '    println!("{}", http_client::error_kind("url: no scheme".to_string()));\n'
        '    println!("{}", http_client::error_kind("tls: nope".to_string()));\n'
        '    println!("{}", http_client::error_kind("framing-conflict: both".to_string()));',
    )
    assert lines == ["timeout", "url", "tls", "protocol"]


def test_reply_from_recorded_text(tmp_path: Path):
    lines = _run(
        tmp_path,
        '    let reply = http_connection::reply_from_text("HTTP/1.1 200 OK\\r\\nContent-Length: 2\\r\\nX-A: 1\\r\\n\\r\\nhi".to_string()).unwrap();\n'
        '    println!("{} {} {}", reply.status, reply.body, reply_header(reply.clone(), "x-a".to_string()).unwrap());',
        include="std:http_connection",
    )
    assert lines == ["200 hi 1"]


# ---------------------------------------------------------------------------
# Real socket
# ---------------------------------------------------------------------------


def test_get_ok(server: _Server, tmp_path: Path):
    lines = _run(
        tmp_path,
        f'    let reply = http_client::get("{server.url("/ok")}".to_string()).unwrap();\n'
        '    println!("{} {}", reply.status, reply.body);\n'
        '    println!("{}", reply_header(reply, "X-Trace".to_string()).unwrap());',
    )
    assert lines == ["200 hello", "abc"]
    assert server.requests[0].startswith(b"GET /ok HTTP/1.1\r\n")
    assert b"Host: 127.0.0.1:" in server.requests[0]


def test_get_chunked(server: _Server, tmp_path: Path):
    lines = _run(
        tmp_path,
        f'    let reply = http_client::get("{server.url("/chunked")}".to_string()).unwrap();\n'
        '    println!("{} [{}]", reply.status, reply.body);\n'
        '    println!("{}", reply_trailer(reply, "X-Sum".to_string()).unwrap());',
    )
    assert lines == ["200 [foobar]", "6"]


def test_get_close_delimited(server: _Server, tmp_path: Path):
    lines = _run(
        tmp_path,
        f'    let reply = http_client::get("{server.url("/close")}".to_string()).unwrap();\n'
        '    println!("{} [{}]", reply.status, reply.body);',
    )
    assert lines == ["200 [body-until-close]"]


def test_get_404_is_a_reply_not_an_error(server: _Server, tmp_path: Path):
    lines = _run(
        tmp_path,
        f'    let reply = http_client::get("{server.url("/404")}".to_string()).unwrap();\n'
        '    println!("{} {} {}", reply.status, reply.body, is_client_error(reply));',
    )
    assert lines == ["404 nope true"]


def test_get_redirect_is_returned_not_followed(server: _Server, tmp_path: Path):
    lines = _run(
        tmp_path,
        f'    let reply = http_client::get("{server.url("/redirect")}".to_string()).unwrap();\n'
        '    println!("{} {}", reply.status, reply_header(reply, "Location".to_string()).unwrap());',
    )
    assert lines == ["302 /ok"]
    # One request: a redirect that was followed would have asked twice.
    assert len(server.requests) == 1


def test_two_replies_on_one_connection_are_kept_apart(server: _Server, tmp_path: Path):
    lines = _run(
        tmp_path,
        f'    let mut conn = http_connection::open("127.0.0.1".to_string(), {server.port}, 5000).unwrap();\n'
        '    let first = conn.exchange("GET /two HTTP/1.1\\r\\nHost: x\\r\\n\\r\\n".to_string()).unwrap();\n'
        '    let second = conn.exchange("GET /two HTTP/1.1\\r\\nHost: x\\r\\n\\r\\n".to_string()).unwrap();\n'
        '    println!("[{}] [{}]", first.body, second.body);\n'
        "    conn.close();",
        include="std:http_connection",
    )
    assert lines == ["[hi] [bye]"]


def test_recv_timeout_is_named(server: _Server, tmp_path: Path):
    lines = _run(
        tmp_path,
        f'    let reply = http_client::get_with_timeout("{server.url("/slow")}".to_string(), 100);\n'
        "    match reply {\n"
        '        Ok(value) => { println!("ok {}", value.status); }\n'
        '        Err(detail) => { println!("err {} {}", detail, http_client::error_kind(detail)); }\n'
        "    }",
    )
    assert lines == ["err timeout timeout"]


def test_connection_refused_names_transport(server: _Server, tmp_path: Path):
    # Bind and close a port so the number is known to be free.
    probe = socket.socket()
    probe.bind(("127.0.0.1", 0))
    free_port = probe.getsockname()[1]
    probe.close()
    lines = _run(
        tmp_path,
        f'    let reply = http_client::get_with_timeout("http://127.0.0.1:{free_port}/".to_string(), 500);\n'
        "    match reply {\n"
        '        Ok(value) => { println!("ok {}", value.status); }\n'
        '        Err(detail) => { println!("{}", http_client::error_kind(detail)); }\n'
        "    }",
    )
    assert lines == ["transport"]


def test_request_head_carries_content_length(tmp_path: Path):
    lines = _run(
        tmp_path,
        '    let ep = http_client::parse_url("http://example.com:8080/x".to_string());\n'
        "    let mut none: Vec<HeaderPair> = Vec::new();\n"
        '    println!("{}", http_client::request_head("post".to_string(), ep.clone(), 4, none.clone()).unwrap().replace("\\r\\n".to_string(), "|".to_string()));\n'
        '    println!("{}", http_client::request_head("get".to_string(), ep.clone(), 0, none).unwrap().split("\\r\\n".to_string()).len());',
    )
    assert lines[0] == (
        "POST /x HTTP/1.1|Host: example.com:8080|User-Agent: polyglot-http/0.1|"
        "Accept: */*|Connection: close|Content-Length: 4||"
    )
    # Six header lines plus the request line equals seven splits of five fields.
    assert "Content-Length" not in lines[1]


@pytest.mark.parametrize(
    "name, value, fragment",
    [
        ("X-Test", "a\\r\\nInjected: 1", "carriage return"),
        ("X-Test", "a\\nInjected: 1", "line feed"),
        ("Host", "elsewhere", "Host is set by the client"),
        ("Content-Length", "9", "Content-Length is set by the client"),
        ("Bad Name", "1", "not a token"),
    ],
)
def test_bad_caller_headers_are_refused(
    tmp_path: Path, name: str, value: str, fragment: str
):
    lines = _run(
        tmp_path,
        '    let ep = http_client::parse_url("http://example.com/".to_string());\n'
        "    let mut extra: Vec<HeaderPair> = Vec::new();\n"
        f'    extra.push(HeaderPair {{ name: "{name}".to_string(), value: "{value}".to_string() }});\n'
        '    match http_client::request_head("GET".to_string(), ep, 0, extra) {\n'
        '        Ok(_) => { println!("accepted"); }\n'
        '        Err(detail) => { println!("{}|{}", detail, http_client::error_kind(detail)); }\n'
        "    }",
    )
    assert fragment in lines[0]
    assert lines[0].endswith("|request")


def test_post_sends_the_body_it_announced(server: _Server, tmp_path: Path):
    lines = _run(
        tmp_path,
        f'    let reply = http_client::post_text("{server.url("/echo")}".to_string(), "hello body".to_string()).unwrap();\n'
        '    println!("{} [{}]", reply.status, reply.body);',
    )
    assert lines == ["200 [hello body]"]
    assert b"Content-Length: 10" in server.requests[0]


def test_post_with_empty_body_sends_no_length(server: _Server, tmp_path: Path):
    lines = _run(
        tmp_path,
        f'    let reply = http_client::post_text("{server.url("/echo")}".to_string(), "".to_string()).unwrap();\n'
        '    println!("{} [{}]", reply.status, reply.body);',
    )
    assert lines == ["200 []"]
    assert b"Content-Length" not in server.requests[0]
