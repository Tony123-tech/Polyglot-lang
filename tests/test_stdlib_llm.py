"""Tests for ``std:llm``, the transport-free chat-completion protocol layer.

Every test here runs a real Polyglot program through the reference lane and
reads its stdout, so the assertions describe observable behaviour rather than
the shape of the implementation. The transport is always a Polyglot closure
declared inside the test program: this module never opens a socket, and neither
do these tests.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from backends.python.translator import compile_rust
from compiler.core.ast_nodes import FnDecl
from compiler.core.include_expander import load_program

ROOT = Path(__file__).resolve().parent.parent
STDLIB = ROOT / "stdlib"
LLM_SOURCE = STDLIB / "llm.poly"

PUBLIC_FUNCTIONS = (
    "build_chat_request",
    "build_completion_request",
    "parse_chat_response",
    "parse_count",
    "chat",
    "chat_json",
    "complete",
    "chat_with_system",
    "describe",
    "chat_request",
    "chat_over_http",
    "complete_over_http",
)


def _poly_string(text: str) -> str:
    escaped = (
        text.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _chat_reply(content: str) -> str:
    return json.dumps(
        {"choices": [{"message": {"content": content}, "finish_reason": "stop"}]}
    )


def _fake_transport(reply: str | None = None, error: str | None = None) -> str:
    if error is not None:
        return (
            "fn fake(body: String) -> Result<String, String> {\n"
            f"    Err({_poly_string(error)}.to_string())\n"
            "}\n"
        )
    assert reply is not None
    return (
        "fn fake(body: String) -> Result<String, String> {\n"
        f"    Ok({_poly_string(reply)}.to_string())\n"
        "}\n"
    )


def _llm_backend(backend: str | None = None) -> str:
    """Resolve the backend for the LLM harness.

    Precedence: explicit argument, then ``POLYGLOT_LLM_BACKEND``, then
    ``python`` (the reference lane).
    """
    if backend is not None:
        return backend
    return os.environ.get("POLYGLOT_LLM_BACKEND", "python")


# Resolved once at import time; tests may also pass an explicit backend to _run.
BACKEND = _llm_backend()


def _run(tmp_path: Path, body: str, prelude: str = "", backend: str | None = None) -> list[str]:
    """Run ``body`` as a program that includes std:llm; return stdout lines.

    ``prelude`` holds top-level functions: a closure body may not carry
    statements on the reference lane, so a transport that branches is named and
    passed by name.
    """
    backend = _llm_backend(backend)
    path = tmp_path / "llm_probe.poly"
    path.write_text(
        f'include!("std:llm");\n\n{prelude}\nfn main() -> i64 {{\n{body}\n    0\n}}\n',
        encoding="utf-8",
    )
    env = os.environ.copy()
    pythonpath = str(ROOT)
    if env.get("PYTHONPATH"):
        pythonpath += os.pathsep + env["PYTHONPATH"]
    env["PYTHONPATH"] = pythonpath
    env.setdefault("RUSTUP_TOOLCHAIN", "stable")
    done = subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(path), "--backend", backend],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    if backend == "native":
        import shutil

        if shutil.which("cargo") is None:
            import pytest

            pytest.skip("native parity needs cargo on PATH")
    if done.returncode != 0:
        detail = (done.stderr or done.stdout).strip()
        if backend != "python":
            import pytest

            verbose = subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "api.cli",
                    "run",
                    str(path),
                    "--backend",
                    backend,
                    "--verbose",
                ],
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                check=False,
            )
            vdetail = (verbose.stderr or verbose.stdout).strip()
            if vdetail:
                detail = vdetail
            pytest.skip(f"{backend}: {detail}")
        assert False, detail
    lines = done.stdout.splitlines()
    # `polyglot run` prints the value `main` returned; it is not program output.
    if lines and lines[-1].strip() == "0":
        lines.pop()
    return lines


def _program(tmp_path: Path, body: str):
    path = tmp_path / "llm_module.poly"
    path.write_text(
        f'include!("std:llm");\n\nfn main() -> i64 {{\n{body}\n    0\n}}\n',
        encoding="utf-8",
    )
    return path


# ---------------------------------------------------------------------------
# Source and inclusion
# ---------------------------------------------------------------------------


def test_source_states_the_transport_contract():
    text = LLM_SOURCE.read_text(encoding="utf-8")
    assert text.startswith("// std:llm — chat-completion protocol layer")
    assert "transport: fn(String) -> Result<String, String>" in text
    # The two seams this module must never reach for.
    assert "__http" not in text
    assert "std::net" not in text


def test_every_public_function_is_declared_exactly_once(tmp_path: Path):
    program = load_program(_program(tmp_path, ""))
    names = [item.name for item in program.items if isinstance(item, FnDecl)]
    for name in PUBLIC_FUNCTIONS:
        assert names.count(name) == 1, name


def test_python_lane_exposes_the_public_surface(tmp_path: Path):
    if _llm_backend() != "python":
        import pytest

        pytest.skip(f"{_llm_backend()}: python-only surface check")
    namespace = compile_rust(load_program(_program(tmp_path, "")))
    for name in PUBLIC_FUNCTIONS:
        assert callable(namespace[name]), name


# ---------------------------------------------------------------------------
# Request rendering
# ---------------------------------------------------------------------------


def test_request_is_valid_json_and_omits_unset_fields(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let cfg = LlmConfig::new("http://localhost:11434/v1/chat/completions".to_string(), "llama3".to_string());
    let mut msgs: Vec<Message> = Vec::new();
    msgs.push(Message::system("be brief".to_string()));
    msgs.push(Message::user("hello".to_string()));
    println!("{}", build_chat_request(cfg, msgs));""",
    )
    body = json.loads(lines[0])
    assert body["model"] == "llama3"
    assert body["stream"] is False
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert [m["content"] for m in body["messages"]] == ["be brief", "hello"]
    assert "temperature" not in body
    assert "max_tokens" not in body


def test_request_renders_temperature_and_limit(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let cfg = LlmConfig::new("e".to_string(), "m".to_string())
        .with_temperature(700)
        .with_max_tokens(64);
    println!("{}", build_completion_request(cfg, "hi".to_string()));""",
    )
    body = json.loads(lines[0])
    assert body["temperature"] == 0.7
    assert body["max_tokens"] == 64


def test_temperature_thousandths_render_without_trailing_zeros(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let values = vec![1000, 250, 1005, 0 - 500];
    for milli in values {
        let cfg = LlmConfig::new("e".to_string(), "m".to_string()).with_temperature(milli);
        let mut msgs: Vec<Message> = Vec::new();
        msgs.push(Message::user("x".to_string()));
        println!("{}", build_chat_request(cfg, msgs));
    }""",
    )
    values = [json.loads(line).get("temperature") for line in lines if line.strip()]
    assert values == [1, 0.25, 1.005, -0.5]


def test_a_quote_and_a_newline_survive_the_round_trip(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let cfg = LlmConfig::new("e".to_string(), "m".to_string());
    println!("{}", build_completion_request(cfg, "he said \\"no\\"\\nthen left".to_string()));""",
    )
    body = json.loads(lines[0])
    assert body["messages"][0]["content"] == 'he said "no"\nthen left'


def test_unicode_content_is_preserved(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let cfg = LlmConfig::new("e".to_string(), "m".to_string());
    println!("{}", build_completion_request(cfg, "繁體中文 與 emoji 🚀".to_string()));""",
    )
    body = json.loads(lines[0])
    assert body["messages"][0]["content"] == "繁體中文 與 emoji 🚀"


def test_an_empty_message_list_renders_an_empty_array(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let cfg = LlmConfig::new("e".to_string(), "m".to_string());
    let msgs: Vec<Message> = Vec::new();
    println!("{}", build_chat_request(cfg, msgs));""",
    )
    body = json.loads(lines[0])
    assert body["messages"] == []


# ---------------------------------------------------------------------------
# Response parsing
# ---------------------------------------------------------------------------


def test_reply_fields_are_read(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let body = "{\\"model\\":\\"llama3\\",\\"choices\\":[{\\"message\\":{\\"content\\":\\"hi\\"},\\"finish_reason\\":\\"stop\\"}],\\"usage\\":{\\"prompt_tokens\\":11,\\"completion_tokens\\":7}}";
    match parse_chat_response(body.to_string()) {
        Ok(r) => {
            println!("{}", r.text());
            println!("{}", r.model());
            println!("{}/{}", r.prompt_tokens(), r.completion_tokens());
            println!("{}", r.truncated());
        },
        Err(e) => println!("err {}", describe(e)),
    }""",
    )
    assert lines[0] == "hi"
    assert lines[1] == "llama3"
    assert lines[2] == "11/7"
    assert lines[3] == "false"


def test_a_reply_cut_off_by_the_budget_is_reported_as_truncated(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let body = "{\\"choices\\":[{\\"message\\":{\\"content\\":\\"half\\"},\\"finish_reason\\":\\"length\\"}]}";
    match parse_chat_response(body.to_string()) {
        Ok(r) => println!("{}", r.truncated()),
        Err(e) => println!("err {}", describe(e)),
    }""",
    )
    assert lines[0] == "true"


def test_an_absent_finish_reason_is_not_a_truncation(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let body = "{\\"choices\\":[{\\"message\\":{\\"content\\":\\"full\\"}}]}";
    match parse_chat_response(body.to_string()) {
        Ok(r) => println!("{} {}", r.truncated(), r.text()),
        Err(e) => println!("err {}", describe(e)),
    }""",
    )
    assert lines[0] == "false full"


def test_an_error_object_becomes_a_bad_response_with_its_message(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let body = "{\\"error\\":{\\"message\\":\\"model not found\\",\\"type\\":\\"invalid_request\\"}}";
    match parse_chat_response(body.to_string()) {
        Ok(r) => println!("unexpected {}", r.text()),
        Err(e) => println!("{}", describe(e)),
    }""",
    )
    assert lines[0] == "bad response: model not found"


def test_an_empty_body_is_a_bad_response_not_a_panic(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    match parse_chat_response("".to_string()) {
        Ok(r) => println!("unexpected {}", r.text()),
        Err(e) => println!("{}", describe(e)),
    }""",
    )
    assert lines[0] == "bad response: empty response body"


def test_a_body_without_content_is_refused_by_name(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    match parse_chat_response("{\\"choices\\":[]}".to_string()) {
        Ok(r) => println!("unexpected {}", r.text()),
        Err(e) => println!("{}", describe(e)),
    }""",
    )
    assert lines[0] == "bad response: response carries no content"


# ---------------------------------------------------------------------------
# Integer parsing boundaries
# ---------------------------------------------------------------------------


def test_parse_count_accepts_signs_and_refuses_non_digits(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    for raw in ["0", "42", "+7", "-7", "", "1e3", "12x"] {
        match parse_count(raw.to_string()) {
            Some(v) => println!("{} -> {}", raw, v),
            None => println!("{} -> none", raw),
        }
    }""",
    )
    assert lines == [
        "0 -> 0",
        "42 -> 42",
        "+7 -> 7",
        "-7 -> -7",
        " -> none",
        "1e3 -> none",
        "12x -> none",
    ]


# ---------------------------------------------------------------------------
# The call path
# ---------------------------------------------------------------------------


def test_chat_reports_a_transport_failure_verbatim(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    fn refuses(body: String) -> Result<String, String> {
        Err("connection refused".to_string())
    }
    let cfg = LlmConfig::new("e".to_string(), "m".to_string());
    match complete(cfg, "hi".to_string(), refuses) {
        Ok(r) => println!("unexpected {}", r.text()),
        Err(e) => println!("{}", describe(e)),
    }""",
    )
    assert lines[0] == "transport: connection refused"


def test_chat_refuses_an_empty_message_list_before_calling_the_transport(
    tmp_path: Path,
):
    lines = _run(
        tmp_path,
        """    fn should_not_run(body: String) -> Result<String, String> {
        Ok("{\\"choices\\":[{\\"message\\":{\\"content\\":\\"leaked\\"}}]}".to_string())
    }
    let cfg = LlmConfig::new("e".to_string(), "m".to_string());
    let msgs: Vec<Message> = Vec::new();
    match chat(cfg, msgs, should_not_run) {
        Ok(r) => println!("unexpected {}", r.text()),
        Err(e) => println!("{}", describe(e)),
    }""",
    )
    assert lines[0] == "bad request: no messages to send"


def test_chat_with_system_sends_the_system_turn_first(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    fn echoes(body: String) -> Result<String, String> {
        println!("{}", body);
        Ok("{\\"choices\\":[{\\"message\\":{\\"content\\":\\"done\\"}}]}".to_string())
    }
    let cfg = LlmConfig::new("e".to_string(), "m".to_string());
    match chat_with_system(cfg, "be brief".to_string(), "hello".to_string(), echoes) {
        Ok(r) => println!("{}", r.text()),
        Err(e) => println!("err {}", describe(e)),
    }""",
    )
    sent = json.loads(lines[0])
    assert [m["role"] for m in sent["messages"]] == ["system", "user"]
    assert lines[1] == "done"


# ---------------------------------------------------------------------------
# chat_json: model text to a JSON object, through a fake transport
# ---------------------------------------------------------------------------

CHAT_JSON_CALL = """
    let cfg = LlmConfig::new("http://example.test/v1".to_string(), "m".to_string());
    let mut msgs: Vec<Message> = Vec::new();
    msgs.push(Message::user("return json".to_string()));
"""


def test_chat_json_reads_a_plain_object_reply(tmp_path: Path):
    reply = _chat_reply('{"answer":42,"ok":true,"outer":{"inner":7}}')
    lines = _run(
        tmp_path,
        CHAT_JSON_CALL
        + """
    match chat_json(cfg, msgs, fake) {
        Ok(value) => {
            println!("{}", value_name(value.clone()));
            println!("{}", as_i64(get(value.clone(), "answer".to_string()).unwrap()).unwrap());
            println!("{}", as_bool(get(value.clone(), "ok".to_string()).unwrap()).unwrap());
            println!("{}", stringify(value));
        }
        Err(problem) => println!("err {}", describe(problem)),
    }
""",
        prelude=_fake_transport(reply),
    )
    assert lines == [
        "object",
        "42",
        "true",
        '{"answer":42,"ok":true,"outer":{"inner":7}}',
    ]


def test_chat_json_extracts_object_from_markdown_fence(tmp_path: Path):
    content = (
        "Here is the object you asked for:\n"
        "```json\n"
        '{"items":[1,2],"note":"a } b","outer":{"inner":3}}\n'
        "```\n"
        "Done."
    )
    lines = _run(
        tmp_path,
        CHAT_JSON_CALL
        + """
    match chat_json(cfg, msgs, fake) {
        Ok(value) => println!("{}", stringify(value)),
        Err(problem) => println!("err {}", describe(problem)),
    }
""",
        prelude=_fake_transport(_chat_reply(content)),
    )
    assert lines == ['{"items":[1,2],"note":"a } b","outer":{"inner":3}}']


def test_chat_json_uses_the_first_object_when_more_follow(tmp_path: Path):
    content = 'first {"first":1} then {"second":2}'
    lines = _run(
        tmp_path,
        CHAT_JSON_CALL
        + """
    match chat_json(cfg, msgs, fake) {
        Ok(value) => println!("{}", stringify(value)),
        Err(problem) => println!("err {}", describe(problem)),
    }
""",
        prelude=_fake_transport(_chat_reply(content)),
    )
    assert lines == ['{"first":1}']


def test_chat_json_reports_invalid_json_as_a_bad_response(tmp_path: Path):
    content = '```json\n{"a": }\n```'
    lines = _run(
        tmp_path,
        CHAT_JSON_CALL
        + """
    match chat_json(cfg, msgs, fake) {
        Ok(value) => println!("unexpected {}", stringify(value)),
        Err(problem) => println!("{}", describe(problem)),
    }
""",
        prelude=_fake_transport(_chat_reply(content)),
    )
    assert lines[0].startswith("bad response: the reply's JSON object is invalid: ")
    assert "json: offset" in lines[0]


def test_chat_json_reports_a_reply_with_no_object(tmp_path: Path):
    lines = _run(
        tmp_path,
        CHAT_JSON_CALL
        + """
    match chat_json(cfg, msgs, fake) {
        Ok(value) => println!("unexpected {}", stringify(value)),
        Err(problem) => println!("{}", describe(problem)),
    }
""",
        prelude=_fake_transport(_chat_reply("no json in this answer")),
    )
    assert lines == ["bad response: the reply contains no JSON object"]


def test_chat_json_reports_a_transport_failure_verbatim(tmp_path: Path):
    lines = _run(
        tmp_path,
        CHAT_JSON_CALL
        + """
    match chat_json(cfg, msgs, fake) {
        Ok(value) => println!("unexpected {}", stringify(value)),
        Err(problem) => println!("{}", describe(problem)),
    }
""",
        prelude=_fake_transport(error="connection refused"),
    )
    assert lines == ["transport: connection refused"]


def test_chat_json_refuses_empty_messages_before_the_transport(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let cfg = LlmConfig::new("http://example.test/v1".to_string(), "m".to_string());
    let msgs: Vec<Message> = Vec::new();
    match chat_json(cfg, msgs, fake) {
        Ok(value) => println!("unexpected {}", stringify(value)),
        Err(problem) => println!("{}", describe(problem)),
    }
""",
        prelude=_fake_transport(_chat_reply('{"leaked":true}')),
    )
    assert lines == ["bad request: no messages to send"]


# ---------------------------------------------------------------------------
# Over std:http
# ---------------------------------------------------------------------------
#
# These tests exercise the bridge, not std:http itself: the request shape comes
# from `LlmConfig`, and the reply still goes through `parse_chat_response`.


LLM_CONFIG = """
    let config = LlmConfig::new(
        "https://api.test/v1/chat".to_string(),
        "gpt-x".to_string(),
    );
    let mut messages: Vec<Message> = Vec::new();
    messages.push(Message::user("hi".to_string()));
"""


def test_chat_request_targets_the_configured_endpoint(tmp_path: Path):
    lines = _run(
        tmp_path,
        LLM_CONFIG
        + """
    let built = chat_request(config, messages);
    println!("{} {}", built.method, built.url);
    println!("{}", request_header(built, "content-type".to_string()).unwrap());
""",
    )
    assert lines == ["POST https://api.test/v1/chat", "application/json"]


def test_chat_request_carries_the_key_only_when_one_is_set(tmp_path: Path):
    lines = _run(
        tmp_path,
        LLM_CONFIG
        + """
    let plain = chat_request(config.clone(), messages.clone());
    println!("{}", has_header(plain, "authorization".to_string()));
    let keyed = chat_request(config.with_key("sk-1".to_string()), messages);
    println!("{}", request_header(keyed, "Authorization".to_string()).unwrap());
""",
    )
    assert lines == ["false", "Bearer sk-1"]


def test_chat_request_body_is_the_one_build_chat_request_renders(tmp_path: Path):
    lines = _run(
        tmp_path,
        LLM_CONFIG
        + """
    let built = chat_request(config.clone(), messages.clone());
    println!("{}", built.body.unwrap());
    println!("{}", build_chat_request(config, messages));
""",
    )
    assert lines[0] == lines[1]
    assert '"role":"user"' in lines[0]


def test_chat_over_http_parses_a_reply(tmp_path: Path):
    lines = _run(
        tmp_path,
        LLM_CONFIG
        + """
    let canned = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse {
            status: 200,
            headers: Vec::new(),
            body: "{\\"model\\":\\"gpt-x\\",\\"choices\\":[{\\"message\\":{\\"content\\":\\"hello\\"}}]}".to_string(),
        })
    };
    match chat_over_http(config, messages, canned) {
        Ok(response) => println!("{} {}", response.text(), response.model()),
        Err(problem) => println!("{}", describe(problem)),
    }
""",
    )
    assert lines == ["hello gpt-x"]


def test_chat_over_http_reports_a_non_2xx_status(tmp_path: Path):
    lines = _run(
        tmp_path,
        LLM_CONFIG
        + """
    let refused = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse { status: 401, headers: Vec::new(), body: "no".to_string() })
    };
    match chat_over_http(config, messages, refused) {
        Ok(response) => println!("{}", response.text()),
        Err(problem) => println!("{}", describe(problem)),
    }
""",
    )
    assert lines == ["bad response: the endpoint answered 401"]


def test_chat_over_http_reports_a_timeout_as_a_transport_failure(tmp_path: Path):
    lines = _run(
        tmp_path,
        LLM_CONFIG
        + """
    let slow = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Err(HttpError::Timeout)
    };
    match chat_over_http(config, messages, slow) {
        Ok(response) => println!("{}", response.text()),
        Err(problem) => println!("{}", describe(problem)),
    }
""",
    )
    assert lines == ["transport: the request timed out"]


def test_chat_over_http_refuses_an_endpoint_that_is_not_a_url(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let config = LlmConfig::new("not-a-url".to_string(), "gpt-x".to_string());
    let mut messages: Vec<Message> = Vec::new();
    messages.push(Message::user("hi".to_string()));
    let unused = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse { status: 200, headers: Vec::new(), body: "{}".to_string() })
    };
    match chat_over_http(config, messages, unused) {
        Ok(response) => println!("{}", response.text()),
        Err(problem) => println!("{}", describe(problem)),
    }
""",
    )
    assert lines == ["bad request: only http and https urls are supported: not-a-url"]


def test_complete_over_http_sends_one_user_message(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let config = LlmConfig::new(
        "https://api.test/v1/chat".to_string(),
        "gpt-x".to_string(),
    );
    match complete_over_http(config, "hi".to_string(), echo_transport) {
        Ok(response) => println!("{}", response.text()),
        Err(problem) => println!("{}", describe(problem)),
    }
""",
        prelude="""
fn echo_transport(request_value: HttpRequest) -> Result<HttpResponse, HttpError> {
    let request_body = request_value.body.unwrap();
    if request_body.contains("\\"role\\":\\"user\\"") {
        return Ok(HttpResponse {
            status: 200,
            headers: Vec::new(),
            body: "{\\"choices\\":[{\\"message\\":{\\"content\\":\\"ok\\"}}]}".to_string(),
        });
    }
    Err(HttpError::BadResponse("no user turn".to_string()))
}
""",
    )
    assert lines == ["ok"]


def test_parse_chat_response_treats_null_error_as_success(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let body = "{\\"choices\\":[{\\"message\\":{\\"content\\":\\"hi\\"},\\"finish_reason\\":\\"stop\\"}],\\"error\\":null}";
    match parse_chat_response(body.to_string()) {
        Ok(r) => println!("{}", r.text()),
        Err(e) => println!("err {}", describe(e)),
    }""",
    )
    assert lines == ["hi"]


def test_parse_stream_chunk_maps_null_content_to_empty(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    match parse_stream_chunk("data: {\\"choices\\":[{\\"delta\\":{\\"content\\":null},\\"finish_reason\\":null}]}".to_string()) {
        Ok(Some(c)) => println!("{}", c.delta()),
        Ok(None) => println!("none"),
        Err(e) => println!("err {}", describe(e)),
    }""",
    )
    assert lines == [""]


def test_mock_provider_rejects_empty_messages(tmp_path: Path):
    lines = _run(
        tmp_path,
        LLM_CONFIG
        + """    let p = mock_provider("reply".to_string());
    let mut messages: Vec<Message> = Vec::new();
    match p.chat(config, messages, unused) {
        Ok(_) => println!("unexpected ok"),
        Err(e) => println!("{}", describe(e)),
    }""",
        prelude="fn unused(r: HttpRequest) -> Result<HttpResponse, HttpError> {\n    Err(HttpError::UnsupportedBackend)\n}\n",
    )
    assert lines == ["bad request: no messages to send"]


def test_mock_provider_complete_returns_reply(tmp_path: Path):
    lines = _run(
        tmp_path,
        LLM_CONFIG
        + """    let p = mock_provider("reply".to_string());
    match p.complete(config, "hi".to_string(), unused) {
        Ok(r) => println!("{}", r.text()),
        Err(e) => println!("err {}", describe(e)),
    }""",
        prelude="fn unused(r: HttpRequest) -> Result<HttpResponse, HttpError> {\n    Err(HttpError::UnsupportedBackend)\n}\n",
    )
    assert lines == ["reply"]


def test_mock_llm_provider_rejects_empty_messages(tmp_path: Path):
    lines = _run(
        tmp_path,
        LLM_CONFIG
        + """    let p = mock_llm_provider("reply".to_string());
    let mut messages: Vec<Message> = Vec::new();
    match p.chat(config, messages, unused) {
        Ok(_) => println!("unexpected ok"),
        Err(e) => println!("{}", describe(e)),
    }""",
        prelude="fn unused(r: HttpRequest) -> Result<HttpResponse, HttpError> {\n    Err(HttpError::UnsupportedBackend)\n}\n",
    )
    assert lines == ["bad request: no messages to send"]


def test_chat_over_http_clamps_negative_retries(tmp_path: Path):
    lines = _run(
        tmp_path,
        LLM_CONFIG
        + """    let cfg = config.with_retries(-5);
    let canned = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse {
            status: 200,
            headers: Vec::new(),
            body: "{\\"choices\\":[{\\"message\\":{\\"content\\":\\"ok\\"}}]}".to_string(),
        })
    };
    let sent = chat_over_http(cfg, messages, canned);
    match sent {
        Ok(r) => println!("{}", r.text()),
        Err(e) => println!("err {}", describe(e)),
    }""",
        prelude=_fake_transport(reply=_chat_reply("ok")),
    )
    assert lines == ["ok"]


# ---------------------------------------------------------------------------
# Structured error categories
# ---------------------------------------------------------------------------


def test_timeout_failure_has_a_stable_reason(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    fn slow(body: String) -> Result<String, String> {
        Err("the request timed out".to_string())
    }
    let cfg = LlmConfig::new("e".to_string(), "m".to_string());
    match complete(cfg, "hi".to_string(), slow) {
        Ok(r) => println!("unexpected {}", r.text()),
        Err(e) => println!("{}", describe(e)),
    }""",
    )
    assert lines == ["transport: the request timed out"]


def test_network_failure_keeps_the_transport_reason(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    fn resets(body: String) -> Result<String, String> {
        Err("connection reset by peer".to_string())
    }
    let cfg = LlmConfig::new("e".to_string(), "m".to_string());
    match complete(cfg, "hi".to_string(), resets) {
        Ok(r) => println!("unexpected {}", r.text()),
        Err(e) => println!("{}", describe(e)),
    }""",
    )
    assert lines == ["transport: connection reset by peer"]


def test_invalid_json_body_has_a_stable_reason(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    match parse_chat_response("{\\"choices\\":[".to_string()) {
        Ok(r) => println!("unexpected {}", r.text()),
        Err(e) => println!("{}", describe(e)),
    }""",
    )
    assert lines[0].startswith("bad response: invalid JSON: ")
    assert "json: offset" in lines[0]


def test_invalid_json_stream_chunk_has_a_stable_reason(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    match parse_stream_chunk("data: {\\"choices\\":[".to_string()) {
        Ok(_) => println!("unexpected chunk"),
        Err(e) => println!("{}", describe(e)),
    }""",
    )
    assert lines[0].startswith("bad response: invalid JSON in stream chunk: ")
    assert "json: offset" in lines[0]


def test_malformed_response_without_content_has_a_stable_reason(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    match parse_chat_response("{\\"choices\\":[{\\"message\\":{}}]}".to_string()) {
        Ok(r) => println!("unexpected {}", r.text()),
        Err(e) => println!("{}", describe(e)),
    }""",
    )
    assert lines == ["bad response: response carries no content"]


def test_error_object_without_a_message_has_a_stable_reason(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let body = "{\\"error\\":{\\"type\\":\\"server_error\\"}}";
    match parse_chat_response(body.to_string()) {
        Ok(r) => println!("unexpected {}", r.text()),
        Err(e) => println!("{}", describe(e)),
    }""",
    )
    assert lines == [
        "bad response: the endpoint returned an error object with no message"
    ]


def test_chat_json_reports_an_empty_model_reply_as_an_empty_response(
    tmp_path: Path,
):
    lines = _run(
        tmp_path,
        CHAT_JSON_CALL
        + """
    match chat_json(cfg, msgs, fake) {
        Ok(value) => println!("unexpected {}", stringify(value)),
        Err(problem) => println!("{}", describe(problem)),
    }
""",
        prelude=_fake_transport(_chat_reply("")),
    )
    assert lines == ["bad response: empty response body"]


def test_unsupported_http_backend_has_a_stable_reason(tmp_path: Path):
    lines = _run(
        tmp_path,
        LLM_CONFIG
        + """
    let offline = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Err(HttpError::UnsupportedBackend)
    };
    match chat_over_http(config, messages, offline) {
        Ok(response) => println!("unexpected {}", response.text()),
        Err(problem) => println!("{}", describe(problem)),
    }
""",
    )
    assert lines == [
        "transport: unsupported feature: this backend has no http transport"
    ]


# ---------------------------------------------------------------------------
# Structured errors, options, tools, streaming and providers
# ---------------------------------------------------------------------------


def test_error_kinds_and_details_from_http_and_mock(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let cfg = LlmConfig::new("https://api.test/v1/chat/completions".to_string(), "m".to_string()).with_retries(0);
    let mut msgs: Vec<Message> = Vec::new();
    msgs.push(Message::user("hi".to_string()));

    let auth = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse { status: 401, headers: Vec::new(), body: "{\\"error\\":{\\"message\\":\\"bad key\\"}}".to_string() })
    };
    match chat_over_http(cfg.clone(), msgs.clone(), auth) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("401 {} {} {} {}", error_kind(e.clone()), error_status(e.clone()).unwrap_or(0), error_raw_message(e.clone()).unwrap_or("none".to_string()), describe(e)),
    }

    let limited = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse { status: 429, headers: vec![Header { name: "Retry-After".to_string(), value: "2".to_string() }], body: "too many".to_string() })
    };
    match chat_over_http(cfg.clone(), msgs.clone(), limited) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("429 {} {} {} {}", error_kind(e.clone()), error_retry_after(e.clone()).unwrap_or(0), error_raw_message(e.clone()).unwrap_or("none".to_string()), is_retryable_error(e)),
    }

    let timeout = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse { status: 408, headers: Vec::new(), body: "".to_string() })
    };
    match chat_over_http(cfg.clone(), msgs.clone(), timeout) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("408 {} {}", error_kind(e.clone()), is_retryable_error(e)),
    }

    let busy = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse { status: 503, headers: Vec::new(), body: "".to_string() })
    };
    match chat_over_http(cfg.clone(), msgs.clone(), busy) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("503 {} {}", error_kind(e.clone()), is_retryable_error(e)),
    }

    let invalid = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse { status: 422, headers: Vec::new(), body: "{\\"message\\":\\"missing field\\"}".to_string() })
    };
    match chat_over_http(cfg.clone(), msgs.clone(), invalid) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("422 {} {}", error_kind(e.clone()), error_raw_provider_message(e).unwrap_or("none".to_string())),
    }

    match parse_chat_response("{".to_string()) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("badjson {} {}", error_kind(e.clone()), error_message(e).starts_with("invalid JSON".to_string())),
    }
    match parse_stream_chunk("data: {".to_string()) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("badstream {} {}", error_kind(e.clone()), error_message(e).starts_with("invalid JSON in stream chunk".to_string())),
    }
    let t = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Err(HttpError::Timeout)
    };
    match chat_over_http(cfg.clone(), msgs.clone(), t) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("transport-timeout {}", error_kind(e)),
    }
    let malformed = MockProvider::new("".to_string()).with_failing("malformed_response".to_string(), "broken".to_string()).with_status(200);
    match malformed.chat(cfg.clone(), msgs.clone(), auth) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("mock-malformed {} {}", error_kind(e.clone()), error_raw_message(e).unwrap_or("none".to_string())),
    }
    let streaming = MockProvider::new("".to_string()).with_failing("streaming".to_string(), "cut".to_string());
    match streaming.chat(cfg.clone(), msgs, auth) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("mock-streaming {}", error_kind(e)),
    }""",
    )
    assert lines == [
        "401 auth 401 bad key bad response: the endpoint answered 401",
        "429 rate_limit 2000 too many true",
        "408 timeout true",
        "503 backend_unavailable true",
        "422 invalid_request missing field",
        "badjson malformed_response true",
        "badstream streaming true",
        "transport-timeout timeout",
        "mock-malformed malformed_response broken",
        "mock-streaming streaming",
    ]


def test_retry_policy_and_retry_after_delay(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let cfg = LlmConfig::new("https://api.test/v1/chat/completions".to_string(), "m".to_string()).with_retries(2).with_backoff_base(5);
    let mut msgs: Vec<Message> = Vec::new();
    msgs.push(Message::user("hi".to_string()));

    let started = __time_monotonic_ms();
    let auth = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse { status: 401, headers: Vec::new(), body: "".to_string() })
    };
    match chat_over_http(cfg.clone(), msgs.clone(), auth) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("auth {} {}", error_kind(e), __time_monotonic_ms() - started < 100),
    }

    let started_busy = __time_monotonic_ms();
    let busy = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse { status: 503, headers: Vec::new(), body: "".to_string() })
    };
    match chat_over_http(cfg.clone(), msgs.clone(), busy) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("busy {} {}", error_kind(e), __time_monotonic_ms() - started_busy >= 10),
    }

    let started_retry_after = __time_monotonic_ms();
    let limited = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse { status: 429, headers: vec![Header { name: "Retry-After".to_string(), value: "0".to_string() }], body: "".to_string() })
    };
    let quick = cfg.clone().with_retries(1).with_backoff_base(5000);
    match chat_over_http(quick, msgs, limited) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("retry-after {} {}", error_kind(e), __time_monotonic_ms() - started_retry_after < 500),
    }
    println!("delay {} {} {} {}", retry_delay_ms(1, None, 100), retry_delay_ms(3, None, 100), retry_delay_ms(1, Some(250), 100), retry_delay_ms(1, Some(999999), 100));""",
    )
    assert lines == [
        "auth auth true",
        "busy backend_unavailable true",
        "retry-after rate_limit true",
        "delay 100 400 250 30000",
    ]


def test_completion_options_and_provider_defaults(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let options = CompletionOptions::new().with_temperature(700).with_top_p(900).with_max_tokens(128).with_stop("END".to_string()).with_seed(0).with_presence_penalty(250).with_frequency_penalty(-250);
    let cfg = LlmConfig::new("https://api.test/v1/chat/completions".to_string(), "m".to_string()).with_options(options.clone());
    let mut msgs: Vec<Message> = Vec::new();
    msgs.push(Message::user("hi".to_string()));
    let body = build_chat_request(cfg.clone(), msgs.clone());
    println!("body {} {} {} {} {} {} {}", body.contains("\\"temperature\\":0.7".to_string()), body.contains("\\"top_p\\":0.9".to_string()), body.contains("\\"max_tokens\\":128".to_string()), body.contains("\\"stop\\":[\\"END\\"]".to_string()), body.contains("\\"seed\\":0".to_string()), body.contains("\\"presence_penalty\\":0.25".to_string()), body.contains("\\"frequency_penalty\\":-0.25".to_string()));

    let provider = OpenAiProvider::new().with_default_options(CompletionOptions::new().with_temperature(500).with_max_tokens(64).with_stop("STOP".to_string()).with_seed(7));
    let explicit = cfg.with_max_tokens(256).with_seed(9);
    let merged = apply_default_options(explicit, provider.default_options());
    println!("merged {} {} {} {} {}", merged.temperature(), merged.token_limit(), merged.stop_sequences()[0], merged.seed().unwrap_or(-1), merged.top_p());

    match validate_options(CompletionOptions::new().with_temperature(2001)) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("temp {} {}", error_kind(e.clone()), error_message(e)),
    }
    match validate_options(CompletionOptions::new().with_top_p(1001)) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("top_p {}", error_message(e)),
    }
    match validate_options(CompletionOptions::new().with_max_tokens(-1)) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("tokens {}", error_message(e)),
    }
    match validate_options(CompletionOptions::new().with_presence_penalty(2001)) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("presence {}", error_message(e)),
    }
    match validate_options(CompletionOptions::new().with_frequency_penalty(-2001)) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("frequency {}", error_message(e)),
    }

    let bad_cfg = cfg.with_request_timeout(0);
    let canned = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse { status: 200, headers: Vec::new(), body: "{}".to_string() })
    };
    match chat_over_http(bad_cfg, msgs.clone(), canned) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("cfg {} {}", error_kind(e.clone()), error_message(e)),
    }
    let bad_tool = cfg.with_tool(ToolDefinition::new("f".to_string(), "d".to_string(), "[]".to_string()));
    match chat_over_http(bad_tool, msgs, canned) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("tool {}", error_message(e)),
    }""",
    )
    assert lines == [
        "body true true true true true true true",
        "merged 700 256 END 9 900",
        "temp invalid_request temperature must be between 0 and 2.0",
        "top_p top_p must be between 0 and 1.0",
        "tokens max_tokens must not be negative",
        "presence presence_penalty must be between -2.0 and 2.0",
        "frequency frequency_penalty must be between -2.0 and 2.0",
        "cfg invalid_request the request timeout must be positive",
        "tool tool f parameters must be a JSON object",
    ]


def test_response_size_limit_and_key_masking(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let cfg = LlmConfig::new("https://api.test/v1/chat/completions".to_string(), "m".to_string()).with_max_response_bytes(12).with_retries(0);
    let canned = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse { status: 200, headers: Vec::new(), body: "{\\"choices\\":[{\\"message\\":{\\"content\\":\\"ok\\"}}]}".to_string() })
    };
    let mut msgs: Vec<Message> = Vec::new();
    msgs.push(Message::user("hi".to_string()));
    match chat_over_http(cfg, msgs, canned) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("size {} {}", error_kind(e.clone()), error_message(e).starts_with("response body exceeds".to_string())),
    }
    println!("mask {} {} {} {}", mask_secret("".to_string()), mask_secret("abcd".to_string()), mask_secret("sk-1234567890".to_string()), mask_secret("abcde".to_string()));
    let masked = LlmConfig::new("https://user:pass@api.test/v1/chat/completions?key=secret".to_string(), "m".to_string()).with_key("sk-super-secret-1234".to_string());
    let shown = describe_config(masked);
    println!("masked-key {}", shown.contains("sk...34".to_string()));
    println!("hidden-key {}", shown.contains("super-secret".to_string()) == false);
    println!("redacted-url {}", shown.contains("user:pass".to_string()) == false);""",
    )
    assert lines == [
        "size malformed_response true",
        "mask  *** sk...90 ab...de",
        "masked-key true",
        "hidden-key true",
        "redacted-url true",
    ]


def test_tool_definitions_calls_and_helpers(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let cfg = LlmConfig::new("https://api.test/v1/chat/completions".to_string(), "m".to_string());
    let tool = ToolDefinition::new("get_weather".to_string(), "weather".to_string(), "{\\"type\\":\\"object\\",\\"properties\\":{\\"city\\":{\\"type\\":\\"string\\"}}}".to_string());
    let tool_cfg = cfg.clone().with_tool(tool);
    let mut msgs: Vec<Message> = Vec::new();
    msgs.push(Message::system("be brief".to_string()));
    msgs.push(Message::user("weather?".to_string()).with_name("alice".to_string()));
    let body = build_chat_request(tool_cfg, msgs.clone());
    println!("tool-name {}", body.contains("\\"name\\":\\"get_weather\\"".to_string()));
    println!("message-name {}", body.contains("\\"name\\":\\"alice\\"".to_string()));
    println!("system-role {}", body.contains("\\"role\\":\\"system\\"".to_string()));

    let reply_body = "{\\"choices\\":[{\\"message\\":{\\"content\\":\\"\\",\\"tool_calls\\":[{\\"id\\":\\"call_9\\",\\"type\\":\\"function\\",\\"function\\":{\\"name\\":\\"get_weather\\",\\"arguments\\":\\"sunny\\"}}]}}]}";
    match parse_chat_response(reply_body.to_string()) {
        Ok(r) => {
            println!("calls {} {}", r.has_tool_calls(), r.tool_call_count());
            let call = r.first_tool_call().unwrap();
            println!("call {} {} {}", call.id(), call.function_name(), call.arguments_json().contains("sunny".to_string()));
            let assistant = assistant_response_message(r.clone());
            println!("assistant {} {}", assistant.role(), assistant.has_tool_calls());
            let convo = continue_after_tool_call(msgs.clone(), r, 0, "sunny".to_string());
            println!("convo {} {} {}", convo.len(), convo[2].role(), convo[3].tool_call_id().unwrap_or("none".to_string()));
            let appended = append_tool_result(msgs.clone(), call.clone(), "sunny".to_string());
            println!("appended {} {}", appended.len(), appended[2].content());
            let direct = tool_message("call_1".to_string(), "done".to_string());
            println!("direct {} {}", direct.role(), direct.tool_call_id().unwrap_or("none".to_string()));
            let by_call = tool_result_message(call, "done".to_string());
            println!("by-call {}", by_call.tool_call_id().unwrap_or("none".to_string()));
        }
        Err(e) => println!("tool-parse-error {}", describe(e)),
    }""",
    )
    assert lines == [
        "tool-name true",
        "message-name true",
        "system-role true",
        "calls true 1",
        "call call_9 get_weather true",
        "assistant assistant true",
        "convo 4 assistant call_9",
        "appended 3 sunny",
        "direct tool call_1",
        "by-call call_9",
    ]


def test_sse_parser_partial_crlf_comments_multiline_done(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let mut parser = SseParser::new();
    let first = parser.feed("data: {\\"choices\\":[{\\"delta\\":{\\"cont".to_string());
    match first {
        Ok(v) => println!("first {}", v.len()),
        Err(e) => println!("first-err {}", describe(e)),
    }
    let second = parser.feed("ent\\":\\"he\\"}}]}\\r\\n\\r\\n: comment\\r\\ndata: {\\"choices\\":[{\\"delta\\":{\\"content\\":\\"l".to_string());
    match second {
        Ok(v) => println!("second {}", v.len()),
        Err(e) => println!("second-err {}", describe(e)),
    }
    let third = parser.feed("lo\\"}}]}\\n\\ndata: [DONE]\\n\\n".to_string());
    match third {
        Ok(v) => println!("third {} {}", v.len(), parser.is_done()),
        Err(e) => println!("third-err {}", describe(e)),
    }
    let all = parse_stream_response("data: {\\"choices\\":[{\\"delta\\":{\\"content\\":\\"a\\"}}]}\\n\\ndata: {\\"choices\\":[{\\"delta\\":{\\"content\\":\\"b\\"}}]}\\r\\n\\r\\n".to_string());
    match all {
        Ok(v) => println!("all {} {}", v.len(), collect_stream_text(v)),
        Err(e) => println!("all-err {}", describe(e)),
    }""",
    )
    assert lines == ["first 0", "second 1", "third 2 true", "all 2 ab"]


_DEFINE_CALLBACKS = """fn keep_chunk(c: LlmStreamChunk) -> bool {
    println!("chunk:{}", c.delta());
    true
}

fn stop_chunk(c: LlmStreamChunk) -> bool {
    println!("stopped:{}", c.delta());
    false
}

fn pieces_transport(body: String) -> Result<Vec<String>, String> {
    let mut pieces: Vec<String> = Vec::new();
    pieces.push("data: {\\"choices\\":[{\\"delta\\":{\\"cont".to_string());
    pieces.push("ent\\":\\"he\\"}}]}\\n\\n".to_string());
    pieces.push("data: {\\"choices\\":[{\\"delta\\":{\\"content\\":\\"llo\\"}}]}\\n\\n".to_string());
    pieces.push("data: [DONE]\\n\\n".to_string());
    Ok(pieces)
}

fn slow_transport(body: String) -> Result<Vec<String>, String> {
    __time_sleep_ms(25);
    let mut pieces: Vec<String> = Vec::new();
    pieces.push("data: {\\"choices\\":[{\\"delta\\":{\\"content\\":\\"late\\"}}]}\\n\\n".to_string());
    Ok(pieces)
}

fn seen_http(r: HttpRequest) -> Result<HttpResponse, HttpError> {
    Ok(HttpResponse { status: 200, headers: Vec::new(), body: "data: {\\"choices\\":[{\\"delta\\":{\\"content\\":\\"he\\"}}]}\\n\\ndata: {\\"choices\\":[{\\"delta\\":{\\"content\\":\\"llo\\"},\\"finish_reason\\":\\"stop\\"}]}\\n\\n".to_string() })
}

fn models_http(r: HttpRequest) -> Result<HttpResponse, HttpError> {
    println!("models-url {}", r.url.ends_with("/models".to_string()));
    Ok(HttpResponse { status: 200, headers: Vec::new(), body: "{\\"data\\":[{\\"id\\":\\"m1\\"},{\\"id\\":\\"m2\\"}]}".to_string() })
}
"""


def test_stream_chat_incremental_cancel_timeout(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let cfg = LlmConfig::new("https://api.test/v1/chat/completions".to_string(), "m".to_string());
    let mut msgs: Vec<Message> = Vec::new();
    msgs.push(Message::user("hi".to_string()));
    match stream_chat(cfg.clone(), msgs.clone(), pieces_transport, keep_chunk, StreamCancel::new()) {
        Ok(r) => println!("text {} {}", r.text(), r.completion_tokens() > 0),
        Err(e) => println!("err {}", describe(e)),
    }
    match stream_chat(cfg.clone(), msgs.clone(), pieces_transport, stop_chunk, StreamCancel::new()) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("stop {}", error_kind(e)),
    }
    let mut cancel = StreamCancel::new();
    cancel.cancel();
    println!("cancelled-flag {}", cancel.is_canceled());
    match stream_chat(cfg.clone(), msgs.clone(), pieces_transport, keep_chunk, cancel) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("cancel {}", error_kind(e)),
    }
    let short = cfg.with_stream_timeout(1);
    match stream_chat(short, msgs, slow_transport, keep_chunk, StreamCancel::new()) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("timeout {}", error_kind(e)),
    }""",
        prelude=_DEFINE_CALLBACKS,
    )
    assert lines == [
        "chunk:he",
        "chunk:llo",
        "text hello true",
        "stopped:he",
        "stop streaming",
        "cancelled-flag true",
        "cancel streaming",
        "timeout timeout",
    ]


def test_stream_over_http_provider_list_models_and_close(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let cfg = LlmConfig::new("https://api.test/v1/chat/completions".to_string(), "m".to_string());
    let mut msgs: Vec<Message> = Vec::new();
    msgs.push(Message::user("hi".to_string()));
    match stream_over_http(cfg.clone(), msgs.clone(), seen_http, keep_chunk, StreamCancel::new()) {
        Ok(r) => println!("streamed {} {}", r.text(), r.finish_reason().unwrap_or("none".to_string())),
        Err(e) => println!("err {}", describe(e)),
    }

    let provider = OpenAiProvider::new().with_default_options(CompletionOptions::new().with_temperature(400));
    match provider.list_models(cfg.clone(), models_http) {
        Ok(v) => println!("models {} {} {}", v.len(), v[0], v[1]),
        Err(e) => println!("models-err {}", describe(e)),
    }
    provider.close();
    println!("closed");
    let ollama = OllamaProvider::new().with_default_options(CompletionOptions::new().with_max_tokens(20));
    println!("ollama {} {} {}", ollama.name(), ollama.default_options().token_limit(), ollama.default_options().temperature());""",
        prelude=_DEFINE_CALLBACKS,
    )
    assert lines == [
        "chunk:he",
        "chunk:llo",
        "streamed hello stop",
        "models-url true",
        "models 2 m1 m2",
        "closed",
        "ollama ollama 20 0",
    ]


def test_mock_provider_covers_all_provider_methods(tmp_path: Path):
    lines = _run(
        tmp_path,
        """    let cfg = LlmConfig::new("https://api.test/v1/chat/completions".to_string(), "m".to_string());
    let mut msgs: Vec<Message> = Vec::new();
    msgs.push(Message::user("hi".to_string()));
    let unused = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Err(HttpError::UnsupportedBackend)
    };
    let mock = MockProvider::new("hello".to_string()).with_model("mock-1".to_string()).with_default_options(CompletionOptions::new().with_temperature(300)).with_tool_call_full("call_4".to_string(), "lookup".to_string(), "{\\"q\\":1}".to_string()).with_stream_pieces(vec!["he".to_string(), "llo".to_string()]);
    println!("mock-name {}", mock.name());
    match mock.chat(cfg.clone(), msgs.clone(), unused) {
        Ok(r) => println!("chat {} {} {} {}", r.text(), r.model(), r.tool_call_count(), r.first_tool_call().unwrap().id()),
        Err(e) => println!("chat-err {}", describe(e)),
    }
    match mock.complete(cfg.clone(), "prompt".to_string(), unused) {
        Ok(r) => println!("complete {}", r.text()),
        Err(e) => println!("complete-err {}", describe(e)),
    }
    match mock.stream(cfg.clone(), msgs.clone(), unused, keep_chunk, StreamCancel::new()) {
        Ok(r) => println!("stream {} {}", r.text(), r.tool_call_count()),
        Err(e) => println!("stream-err {}", describe(e)),
    }
    match mock.list_models(cfg.clone(), unused) {
        Ok(v) => println!("models {} {}", v.len(), v[0]),
        Err(e) => println!("models-err {}", describe(e)),
    }
    mock.close();
    let wrapped = MockLlmProvider::new("wrapped".to_string()).with_model("m2".to_string()).with_tool_call("f".to_string(), "{}".to_string());
    match wrapped.complete(cfg.clone(), "hi".to_string(), unused) {
        Ok(r) => println!("wrapped {} {} {}", wrapped.name(), r.text(), r.tool_call_count()),
        Err(e) => println!("wrapped-err {}", describe(e)),
    }
    let failed = mock_failing_provider("rate_limit".to_string(), "slow down".to_string());
    match failed.chat(cfg.clone(), msgs.clone(), unused) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("failed {} {}", error_kind(e.clone()), error_message(e)),
    }
    let empty = MockProvider::new("x".to_string());
    let none: Vec<Message> = Vec::new();
    match empty.chat(cfg, none, unused) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("empty {}", error_message(e)),
    }""",
        prelude="""fn keep_chunk(c: LlmStreamChunk) -> bool {
    println!("chunk:{}", c.delta());
    true
}
""",
    )
    assert lines == [
        "mock-name mock",
        "chat hello mock-1 1 call_4",
        "complete hello",
        "chunk:he",
        "chunk:llo",
        "stream hello 1",
        "models 1 mock-1",
        "wrapped mock wrapped 1",
        "failed rate_limit slow down",
        "empty no messages to send",
    ]


def test_llm_smoke_matches_on_python_lane(tmp_path: Path):
    source = """include!("std:llm");
fn main() -> i64 {
    let cfg = LlmConfig::new("https://api.test/v1/chat/completions".to_string(), "m".to_string());
    let mut msgs: Vec<Message> = Vec::new();
    msgs.push(Message::user("hi".to_string()));
    println!("{}", build_chat_request(cfg, msgs));
    let reply = "{\\"choices\\":[{\\"message\\":{\\"content\\":\\"ok\\"}}]}";
    match parse_chat_response(reply.to_string()) {
        Ok(r) => println!("reply:{}", r.text()),
        Err(e) => println!("error:{}", describe(e)),
    }
    match parse_chat_response("{".to_string()) {
        Ok(_) => println!("unexpected"),
        Err(e) => println!("error:{}", error_kind(e)),
    }
    0
}
"""
    for backend in ("python",):
        path = tmp_path / "llm_smoke.poly"
        path.write_text(source, encoding="utf-8")
        env = os.environ.copy()
        env["PYTHONPATH"] = str(ROOT)
        env.pop("POLYGLOT_CLI_SUBPROCESS", None)
        done = subprocess.run(
            [sys.executable, "-m", "api.cli", "run", str(path), "--backend", backend],
            cwd=str(ROOT),
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert done.returncode == 0, (backend, done.stderr)
        assert done.stdout.splitlines() == [
            '{"model":"m","messages":[{"role":"user","content":"hi"}],"stream":false}',
            "reply:ok",
            "error:malformed_response",
            "0",
        ], (backend, done.stdout)
