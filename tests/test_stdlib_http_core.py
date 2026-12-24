"""Tests for ``std:http_core``, the sans-IO HTTP/1.1 framing machine.

Every test runs a real Polyglot program through the reference lane and reads its
stdout, so the assertions describe what the parser reports, not how it is
written. No test opens a socket: the parser is fed strings, one byte at a time
where the point is that a message boundary must not depend on how the bytes were
split.

The events are rendered as one line each — ``status 200 OK``, ``header N:V``,
``body [..]``, ``failed code [detail]`` — because a test that asserted on a
struct field would pass while the event order, which is the contract, drifted.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
STDLIB = ROOT / "stdlib"
CORE_SOURCE = STDLIB / "http_core.poly"

PUBLIC_FUNCTIONS = (
    "new_parser",
    "new_parser_with_limits",
    "is_failure",
    "is_end",
    "event_name",
    "phase_name",
    "header_name_is",
    "header_value",
    "encode_request_head",
    "encode_chunk",
    "encode_last_chunk",
    "encode_chunked_body",
    "parse_content_length",
    "states_chunked",
)

# Renders one event per line, and drives a parser either in one push or one byte
# at a time. Kept in the program rather than in Python so the assertions are
# about the module's own events.
PRELUDE = """
fn describe(e: HttpEvent) -> String {
    let name = http_core::event_name(e.clone());
    if name == "status".to_string() {
        let info = match e {
            HttpEvent::Status(value) => { value }
            _ => { StatusInfo { status: -1, reason: "-".to_string() } }
        };
        return format!("status {} {}", info.status, info.reason);
    }
    if name == "header".to_string() {
        let pair = match e {
            HttpEvent::Header(value) => { value }
            _ => { HeaderPair { name: "-".to_string(), value: "-".to_string() } }
        };
        return format!("header {}:{}", pair.name, pair.value);
    }
    if name == "trailer".to_string() {
        let pair = match e {
            HttpEvent::Trailer(value) => { value }
            _ => { HeaderPair { name: "-".to_string(), value: "-".to_string() } }
        };
        return format!("trailer {}:{}", pair.name, pair.value);
    }
    if name == "body".to_string() {
        let bytes = match e {
            HttpEvent::Body(value) => { value }
            _ => { "-".to_string() }
        };
        return format!("body [{}]", bytes);
    }
    if name == "failed".to_string() {
        let problem = match e {
            HttpEvent::Failed(value) => { value }
            _ => { Problem { code: "-".to_string(), detail: "-".to_string() } }
        };
        return format!("failed {} [{}]", problem.code, problem.detail);
    }
    return name;
}

fn pull(parser: &mut Parser, text: String) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    let events = parser.feed(text);
    let mut i = 0;
    while i < (events.len() as i64) {
        out.push(describe(events[i as usize].clone()));
        i = i + 1;
    }
    return out;
}

fn pull_bytes(parser: &mut Parser, text: String) -> Vec<String> {
    let mut out: Vec<String> = Vec::new();
    let chars = text.chars();
    let mut i = 0;
    while i < (chars.len() as i64) {
        let events = parser.feed(chars[i as usize].clone());
        let mut j = 0;
        while j < (events.len() as i64) {
            let line = describe(events[j as usize].clone());
            if line != "need-more-input".to_string() {
                out.push(line);
            }
            j = j + 1;
        }
        i = i + 1;
    }
    return out;
}

fn emit(lines: Vec<String>) {
    let mut i = 0;
    while i < (lines.len() as i64) {
        println!("{}", lines[i as usize]);
        i = i + 1;
    }
}
"""


def _run(tmp_path: Path, body: str) -> list[str]:
    path = tmp_path / "http_core_probe.poly"
    path.write_text(
        f'include!("std:http_core");\n\n{PRELUDE}\nfn main() -> i64 {{\n{body}\n    0\n}}\n',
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


def _merge_bodies(lines: list[str]) -> list[str]:
    """Join adjacent ``body [...]`` lines.

    A parser fed one byte at a time must report the same bytes in the same order
    but cannot report them in the same number of events, so body events are
    compared as a stream rather than as a count.
    """
    merged: list[str] = []
    for line in lines:
        if line.startswith("body [") and merged and merged[-1].startswith("body ["):
            merged[-1] = "body [" + merged[-1][6:-1] + line[6:-1] + "]"
        else:
            merged.append(line)
    return merged


def _render(text: str) -> str:
    """A Polyglot string literal for `text`."""
    escaped = (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


# ---------------------------------------------------------------------------
# Source and public surface
# ---------------------------------------------------------------------------


def test_source_states_that_it_opens_nothing():
    text = CORE_SOURCE.read_text(encoding="utf-8")
    assert text.startswith("// std:http_core")
    # The whole point: no seam, no socket, no host HTTP client.
    for forbidden in ("__tcp", "__http", "socket.", "urllib", "subprocess"):
        assert forbidden not in text


def test_source_documents_the_refusals():
    text = CORE_SOURCE.read_text(encoding="utf-8")
    for phrase in (
        "request-smuggling",
        "framing-conflict",
        "too-large",
        "protocol-error",
    ):
        assert phrase in text


def test_every_public_function_is_declared_exactly_once():
    text = CORE_SOURCE.read_text(encoding="utf-8")
    for name in PUBLIC_FUNCTIONS:
        assert text.count(f"pub fn {name}(") == 1, name


# ---------------------------------------------------------------------------
# Content-Length framing
# ---------------------------------------------------------------------------


def test_content_length_body(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser();\n"
        '    emit(pull(&mut p, "HTTP/1.1 200 OK\\r\\nContent-Length: 2\\r\\n\\r\\nhi".to_string()));',
    )
    assert lines == [
        "status 200 OK",
        "header Content-Length:2",
        "headers-end",
        "body [hi]",
        "message-end",
    ]


def test_byte_at_a_time_matches_one_push(tmp_path: Path):
    message = "HTTP/1.1 200 OK\r\nContent-Length: 2\r\n\r\nhi"
    lines = _run(
        tmp_path,
        f"    let mut once = new_parser();\n"
        f"    emit(pull(&mut once, {_render(message)}.to_string()));\n"
        f"    let mut each = new_parser();\n"
        f"    emit(pull_bytes(&mut each, {_render(message)}.to_string()));",
    )
    merged = _merge_bodies(lines)
    half = len(merged) // 2
    assert merged[:half] == merged[half:]
    assert merged[half:] == [
        "status 200 OK",
        "header Content-Length:2",
        "headers-end",
        "body [hi]",
        "message-end",
    ]


def test_zero_length_body_ends_immediately(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser();\n"
        '    emit(pull(&mut p, "HTTP/1.1 201 Created\\r\\nContent-Length: 0\\r\\n\\r\\n".to_string()));',
    )
    assert lines[-1] == "message-end"
    assert "body []" not in lines


# ---------------------------------------------------------------------------
# Chunked framing
# ---------------------------------------------------------------------------


CHUNKED = (
    "HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"
    "5\r\nhello\r\n6\r\n world\r\n0\r\nEtag: x\r\n\r\n"
)


def test_chunked_body_with_trailer(tmp_path: Path):
    lines = _run(
        tmp_path,
        f"    let mut p = new_parser();\n    emit(pull_bytes(&mut p, {_render(CHUNKED)}.to_string()));",
    )
    assert _merge_bodies(lines) == [
        "status 200 OK",
        "header Transfer-Encoding:chunked",
        "headers-end",
        "body [hello world]",
        "trailer Etag:x",
        "message-end",
    ]


def test_chunk_extension_is_ignored(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser();\n"
        '    emit(pull(&mut p, "HTTP/1.1 200 OK\\r\\nTransfer-Encoding: chunked\\r\\n\\r\\n3;name=value\\r\\nabc\\r\\n0\\r\\n\\r\\n".to_string()));',
    )
    assert "body [abc]" in lines
    assert lines[-1] == "message-end"


def test_chunk_size_uppercase_hex(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser();\n"
        '    emit(pull(&mut p, "HTTP/1.1 200 OK\\r\\nTransfer-Encoding: chunked\\r\\n\\r\\nA\\r\\nabcdefghij\\r\\n0\\r\\n\\r\\n".to_string()));',
    )
    assert "body [abcdefghij]" in lines


def test_chunk_size_not_hex_fails(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser();\n"
        '    emit(pull(&mut p, "HTTP/1.1 200 OK\\r\\nTransfer-Encoding: chunked\\r\\n\\r\\nzz\\r\\nabc".to_string()));',
    )
    assert lines[-1].startswith("failed protocol-error")
    assert "chunk size is not hex" in lines[-1]


def test_chunk_data_without_crlf_fails(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser();\n"
        '    emit(pull(&mut p, "HTTP/1.1 200 OK\\r\\nTransfer-Encoding: chunked\\r\\n\\r\\n2\\r\\nabXY".to_string()));',
    )
    assert lines[-1].startswith("failed protocol-error")
    assert "CRLF" in lines[-1]


# ---------------------------------------------------------------------------
# Framing conflicts
# ---------------------------------------------------------------------------


def test_chunked_and_content_length_is_refused(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser();\n"
        '    emit(pull(&mut p, "HTTP/1.1 200 OK\\r\\nContent-Length: 3\\r\\nTransfer-Encoding: chunked\\r\\n\\r\\n".to_string()));',
    )
    assert lines[-1].startswith("failed framing-conflict")
    assert "both" in lines[-1]


def test_two_disagreeing_content_lengths_are_refused(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser();\n"
        '    emit(pull(&mut p, "HTTP/1.1 200 OK\\r\\nContent-Length: 3\\r\\nContent-Length: 4\\r\\n\\r\\nabc".to_string()));',
    )
    assert lines[-1].startswith("failed framing-conflict")
    assert "disagree" in lines[-1]


def test_two_agreeing_content_lengths_are_accepted(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser();\n"
        '    emit(pull(&mut p, "HTTP/1.1 200 OK\\r\\nContent-Length: 3\\r\\nContent-Length: 3\\r\\n\\r\\nabc".to_string()));',
    )
    assert "body [abc]" in lines
    assert lines[-1] == "message-end"


def test_chunked_announced_twice_is_refused(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser();\n"
        '    emit(pull(&mut p, "HTTP/1.1 200 OK\\r\\nTransfer-Encoding: chunked\\r\\nTransfer-Encoding: chunked\\r\\n\\r\\n".to_string()));',
    )
    assert lines[-1].startswith("failed protocol-error")
    assert "twice" in lines[-1]


# ---------------------------------------------------------------------------
# Statuses that carry no body
# ---------------------------------------------------------------------------


def test_204_has_no_body(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser();\n"
        '    emit(pull(&mut p, "HTTP/1.1 204 No Content\\r\\nX-Trace: 1\\r\\n\\r\\n".to_string()));',
    )
    assert lines == [
        "status 204 No Content",
        "header X-Trace:1",
        "headers-end",
        "message-end",
    ]


def test_304_with_a_body_is_refused(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser();\n"
        '    emit(pull(&mut p, "HTTP/1.1 304 Not Modified\\r\\nContent-Length: 5\\r\\n\\r\\n".to_string()));',
    )
    assert lines[-1].startswith("failed framing-conflict")
    assert "304" in lines[-1]


def test_204_with_chunked_is_refused(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser();\n"
        '    emit(pull(&mut p, "HTTP/1.1 204 No Content\\r\\nTransfer-Encoding: chunked\\r\\n\\r\\n".to_string()));',
    )
    assert lines[-1].startswith("failed framing-conflict")


# ---------------------------------------------------------------------------
# Keep-alive: the boundary is the parser's decision
# ---------------------------------------------------------------------------


def test_two_messages_on_one_buffer(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser();\n"
        '    emit(pull(&mut p, "HTTP/1.1 200 OK\\r\\nContent-Length: 2\\r\\n\\r\\nhiHTTP/1.1 404 Not Found\\r\\nContent-Length: 0\\r\\n\\r\\n".to_string()));\n'
        '    println!("idle {}", p.is_idle());',
    )
    assert lines.count("message-end") == 2
    assert "status 404 Not Found" in lines
    assert lines[-1] == "idle true"


def test_partial_message_leaves_the_parser_busy(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser();\n"
        '    emit(pull(&mut p, "HTTP/1.1 200 OK\\r\\nContent-Length: 5\\r\\n\\r\\nhi".to_string()));\n'
        '    println!("idle {}", p.is_idle());\n'
        '    println!("phase {}", http_core::phase_name(p));',
    )
    assert "body [hi]" in lines
    assert "idle false" in lines
    assert "phase body" in lines


# ---------------------------------------------------------------------------
# Close-delimited bodies
# ---------------------------------------------------------------------------


def test_body_until_close(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser();\n"
        '    emit(pull(&mut p, "HTTP/1.0 200 OK\\r\\n\\r\\nbody".to_string()));\n'
        "    let closing = p.finish();\n"
        '    println!("finish {}", http_core::event_name(closing[0].clone()));',
    )
    assert "body [body]" in lines
    assert lines[-1] == "finish message-end"


def test_truncated_header_block_fails_on_finish(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser();\n"
        '    emit(pull(&mut p, "HTTP/1.1 200 OK\\r\\nX: 1\\r\\n".to_string()));\n'
        "    let closing = p.finish();\n"
        "    println!(http_core::event_name(closing[0].clone()));",
    )
    assert lines[-1] == "failed"


# ---------------------------------------------------------------------------
# Limits
# ---------------------------------------------------------------------------


def test_body_limit_is_enforced(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser_with_limits(1024, 4);\n"
        '    emit(pull(&mut p, "HTTP/1.1 200 OK\\r\\nContent-Length: 10\\r\\n\\r\\n0123456789".to_string()));',
    )
    assert lines[-1].startswith("failed too-large")
    assert "body exceeds 4" in lines[-1]


def test_line_limit_is_enforced(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser_with_limits(16, 1024);\n"
        '    emit(pull(&mut p, "HTTP/1.1 200 OK\\r\\nX-Long: aaaaaaaaaaaaaaaaaaaaaaaaaaaaaa".to_string()));',
    )
    assert lines[-1].startswith("failed too-large")


# ---------------------------------------------------------------------------
# Malformed input
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "raw, fragment",
    [
        ("HTTP/1.1 abc OK\\r\\n\\r\\n", "status code"),
        ("HTTP/1.1 999 Nope\\r\\n\\r\\n", "out of range"),
        ("HTTP/9.9 200 OK\\r\\n\\r\\n", "unsupported HTTP version"),
        ("SMTP/1.1 200 OK\\r\\n\\r\\n", "does not start with"),
        ("HTTP/1.1 20 OK\\r\\n\\r\\n", "three digits"),
    ],
)
def test_bad_status_line_is_refused(tmp_path: Path, raw: str, fragment: str):
    lines = _run(
        tmp_path,
        f'    let mut p = new_parser();\n    emit(pull(&mut p, "{raw}".to_string()));',
    )
    assert lines[-1].startswith("failed protocol-error")
    assert fragment in lines[-1]


@pytest.mark.parametrize(
    "raw, fragment",
    [
        ("HTTP/1.1 200 OK\\r\\nno-colon-here\\r\\n\\r\\n", "no colon"),
        ("HTTP/1.1 200 OK\\r\\nBad Name: 1\\r\\n\\r\\n", "not a token"),
        ("HTTP/1.1 200 OK\\r\\n folded: 1\\r\\n\\r\\n", "obsolete line folding"),
    ],
)
def test_bad_header_line_is_refused(tmp_path: Path, raw: str, fragment: str):
    lines = _run(
        tmp_path,
        f'    let mut p = new_parser();\n    emit(pull(&mut p, "{raw}".to_string()));',
    )
    assert lines[-1].startswith("failed protocol-error")
    assert fragment in lines[-1]


def test_failure_is_sticky(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut p = new_parser();\n"
        '    emit(pull(&mut p, "HTTP/1.1 200 OK\\r\\nno-colon\\r\\n\\r\\n".to_string()));\n'
        '    emit(pull(&mut p, "HTTP/1.1 200 OK\\r\\n\\r\\n".to_string()));',
    )
    assert lines[1].startswith("failed protocol-error")
    assert lines[2] == lines[1]


# ---------------------------------------------------------------------------
# Encoders and small helpers
# ---------------------------------------------------------------------------


def test_request_head_encoding(tmp_path: Path):
    lines = _run(
        tmp_path,
        "    let mut headers: Vec<HeaderPair> = Vec::new();\n"
        '    headers.push(HeaderPair { name: "Host".to_string(), value: "example.com".to_string() });\n'
        '    headers.push(HeaderPair { name: "Accept".to_string(), value: "*/*".to_string() });\n'
        '    let head = http_core::encode_request_head("get".to_string(), "/x".to_string(), headers);\n'
        '    println!("{}", head.replace("\\r\\n".to_string(), "|".to_string()));',
    )
    assert lines[0] == "GET /x HTTP/1.1|Host: example.com|Accept: */*||"


def test_chunk_encoding_round_trips(tmp_path: Path):
    lines = _run(
        tmp_path,
        '    let body = http_core::encode_chunked_body("hello".to_string());\n'
        "    let mut p = new_parser();\n"
        '    let head = "HTTP/1.1 200 OK\\r\\nTransfer-Encoding: chunked\\r\\n\\r\\n";\n'
        '    emit(pull(&mut p, format!("{}{}", head, body)));',
    )
    assert "body [hello]" in lines
    assert lines[-1] == "message-end"


def test_last_chunk_is_zero_length(tmp_path: Path):
    lines = _run(
        tmp_path,
        '    println!("{}", http_core::encode_last_chunk().replace("\\r\\n".to_string(), "|".to_string()));',
    )
    assert lines[0] == "0||"


def test_helper_queries(tmp_path: Path):
    lines = _run(
        tmp_path,
        '    let pair = HeaderPair { name: "Content-Length".to_string(), value: " 7 ".to_string() };\n'
        '    println!("{}", http_core::header_name_is(pair.clone(), "content-length".to_string()));\n'
        "    let mut headers: Vec<HeaderPair> = Vec::new();\n"
        '    headers.push(HeaderPair { name: "X-A".to_string(), value: "1".to_string() });\n'
        '    headers.push(HeaderPair { name: "x-a".to_string(), value: "2".to_string() });\n'
        '    println!("{}", http_core::header_value(headers, "X-A".to_string()).unwrap());\n'
        '    println!("{}", http_core::parse_content_length(" 42 ".to_string()));\n'
        '    println!("{}", http_core::parse_content_length("-1".to_string()));\n'
        '    println!("{}", http_core::states_chunked("gzip, CHUNKED".to_string()));',
    )
    assert lines == ["true", "1", "42", "-1", "true"]


def test_empty_feed_asks_for_more(tmp_path: Path):
    lines = _run(
        tmp_path,
        '    let mut p = new_parser();\n    emit(pull(&mut p, "".to_string()));',
    )
    assert lines == ["need-more-input"]
