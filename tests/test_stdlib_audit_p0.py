"""Regression tests for the stdlib audit P0 correctness fixes."""

from __future__ import annotations

import contextlib
import os
import socket
import subprocess
import sys
import threading
from pathlib import Path

from backends.python.translator import compile_rust
from compiler.core.include_expander import load_program

ROOT = Path(__file__).resolve().parent.parent


def _module_ns(tmp_path: Path, module: str) -> dict:
    path = tmp_path / f"{module}_audit.poly"
    path.write_text(
        f'include!("std:{module}");\nfn main() -> i64 {{ 0 }}\n', encoding="utf-8"
    )
    return compile_rust(load_program(path))


def test_str_utils_unicode_bounds_and_rewrites(tmp_path: Path) -> None:
    ns = _module_ns(tmp_path, "str_utils")
    assert ns["trim_matches"]("éxé", "é") == "x"
    assert ns["trim_matches"]("héllo", "h") == "éllo"
    assert ns["split_once"]("α:β:γ", ":").unwrap() == "β:γ"
    assert ns["reverse_text"]("héllo😀") == "😀olléh"
    assert ns["char_slice"]("héllo", 1, 4) == "éll"
    assert ns["truncate_chars"]("héllo", 2) == "hé"
    assert ns["capitalize"]("éléphant") == "Éléphant"


def test_yaml_escaped_quote_quoted_key_and_inline_comment(tmp_path: Path) -> None:
    ns = _module_ns(tmp_path, "yaml")
    parsed = ns["parse_scalar"]('"say \\"hi\\""').unwrap()
    assert parsed == 'say "hi"'

    mapped = ns["parse_map"]('"a:b": 1\nnote: "x # y" # trailing\nport: 8080 # inline\n').unwrap()
    values = {entry.key(): entry.value() for entry in mapped}
    assert values["a:b"] == "1"
    assert values["note"] == "x # y"
    assert values["port"] == "8080"


def test_llm_response_uses_parsed_json_paths(tmp_path: Path) -> None:
    ns = _module_ns(tmp_path, "llm")
    body = (
        '{"meta":{"message":"wrong"},"error":null,"model":"m",'
        '"choices":[{"message":{"content":"real"},"finish_reason":"stop"}],'
        '"usage":{"prompt_tokens":2,"completion_tokens":3}}'
    )
    response = ns["parse_chat_response"](body).unwrap()
    assert response.text() == "real"
    assert response.model() == "m"
    assert response.prompt_tokens() == 2
    assert response.completion_tokens() == 3

    error_body = '{"meta":{"message":"wrong"},"error":{"message":"right"}}'
    failed = ns["parse_chat_response"](error_body)
    assert failed.is_err()
    assert "right" in ns["describe"](failed.unwrap_err())


def test_hash_string_hashes_full_utf8_bytes(tmp_path: Path) -> None:
    ns = _module_ns(tmp_path, "hash")
    # U+00E9 and U+01E9 previously truncated to the same low byte.
    assert ns["hash_string"]("é", 7) != ns["hash_string"]("ǩ", 7)
    assert ns["hash_string"]("hello", 7) == ns["hash_string"]("hello", 7)


def test_csv_quoted_newlines_and_roundtrip(tmp_path: Path) -> None:
    ns = _module_ns(tmp_path, "csv")
    text = 'a,"line1\nline2",b\n"x,y",z,"say ""hi"""\n'
    rows = ns["csv_split_rows"](text)
    assert rows == [
        ["a", "line1\nline2", "b"],
        ["x,y", "z", 'say "hi"'],
    ]
    assert ns["csv_split_rows"](ns["csv_join_rows"](rows)) == rows
    assert ns["csv_join_row"](["a", "b,c", 'd"e']) == 'a,"b,c","d""e"'


def test_url_utf8_percent_decode_and_query_equals(tmp_path: Path) -> None:
    ns = _module_ns(tmp_path, "url")
    for text in ["héllo ✓", "a b+c", "日本語 & %"]:
        assert ns["url_decode"](ns["url_encode"](text)) == text
    assert ns["url_decode"]("%E2%9C%93") == "✓"
    pairs = ns["url_parse_query"]("a=b=c&x=%E2%9C%93&empty=")
    assert pairs == [["a", "b=c"], ["x", "✓"], ["empty", ""]]


def test_fmt_negative_timestamps_and_durations(tmp_path: Path) -> None:
    ns = _module_ns(tmp_path, "fmt")
    assert ns["format_timestamp_unix_utc"](-1) == "1969-12-31T23:59:59Z"
    assert ns["format_timestamp_unix_date"](-1) == "1969-12-31"
    assert ns["format_timestamp_unix_time"](-1) == "23:59:59"
    assert ns["format_timestamp_unix_date"](-86400) == "1969-12-31"
    assert ns["format_i64_duration_ms"](-1500) == "-1s"


def test_hex_strict_decode_rejects_malformed_input(tmp_path: Path) -> None:
    ns = _module_ns(tmp_path, "hex")
    assert ns["hex_decode_strict"]("6869").unwrap() == [104, 105]
    assert ns["hex_decode_strict"]("686").is_err()
    assert ns["hex_decode_strict"]("68zz").is_err()
    assert ns["hex_decode"]("686") == []
    assert ns["hex_is_valid"]("6869") is True
    assert ns["hex_is_valid"]("68g9") is False


def test_random_rotation_edges_do_not_panic(tmp_path: Path) -> None:
    ns = _module_ns(tmp_path, "random")
    assert ns["_rotl"](1, 0) == 1
    assert ns["_rotl"](1, 64) == 1
    assert ns["_rotl"](1, 65) == 2
    assert ns["_shr"](8, 64) == 0
    assert ns["_pow2"](64) == 0


class _EchoServer:
    def __init__(self) -> None:
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.listen(4)
        self.port = self.sock.getsockname()[1]
        self.stop = threading.Event()
        self.request = b""
        self.thread = threading.Thread(target=self._serve, daemon=True)

    def _serve(self) -> None:
        self.sock.settimeout(0.2)
        while not self.stop.is_set():
            try:
                conn, _ = self.sock.accept()
            except OSError:
                continue
            with conn:
                conn.settimeout(2.0)
                request = b""
                while b"\r\n\r\n" not in request:
                    piece = conn.recv(4096)
                    if not piece:
                        return
                    request += piece
                head, _, body = request.partition(b"\r\n\r\n")
                length = 0
                for line in head.split(b"\r\n"):
                    if line.lower().startswith(b"content-length:"):
                        length = int(line.split(b":")[1])
                while len(body) < length:
                    more = conn.recv(4096)
                    if not more:
                        break
                    body += more
                self.request = head + b"\r\n\r\n" + body[:length]
                conn.sendall(
                    b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok"
                )
            return

    def close(self) -> None:
        self.stop.set()
        self.thread.join(timeout=3)
        self.sock.close()


def test_http_client_posts_utf8_byte_length(tmp_path: Path) -> None:
    server = _EchoServer()
    server.thread.start()
    try:
        source = (
            'include!("std:http_client");\n'
            "fn main() -> i64 {\n"
            f'    match post_text("http://127.0.0.1:{server.port}/echo".to_string(), "héllo".to_string()) {{\n'
            '        Ok(reply) => { println!("{}", reply.body); 0 }\n'
            '        Err(error) => { println!("err {}", error); 0 }\n'
            "    }\n"
            "}\n"
        )
        path = tmp_path / "post_utf8.poly"
        path.write_text(source, encoding="utf-8")
        env = os.environ.copy()
        pythonpath = str(ROOT)
        if env.get("PYTHONPATH"):
            pythonpath += os.pathsep + env["PYTHONPATH"]
        env["PYTHONPATH"] = pythonpath
        result = subprocess.run(
            [sys.executable, "-m", "api.cli", "run", str(path)],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        assert result.returncode == 0, result.stderr
        request_head, _, request_body = server.request.partition(b"\r\n\r\n")
        assert b"Content-Length: 6" in request_head
        assert request_body == "héllo".encode("utf-8")
        assert result.stdout.splitlines()[0] == "ok"
    finally:
        with contextlib.suppress(OSError):
            server.close()
