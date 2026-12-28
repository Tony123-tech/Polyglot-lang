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


def _run(tmp_path: Path, body: str, prelude: str = "") -> list[str]:
    """Run ``body`` as a program that includes std:llm; return stdout lines.

    ``prelude`` holds top-level functions: a closure body may not carry
    statements on the reference lane, so a transport that branches is named and
    passed by name.
    """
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
    match p.chat(config, messages, fake) {
        Ok(_) => println!("unexpected ok"),
        Err(e) => println!("{}", describe(e)),
    }""",
        prelude=_fake_transport(reply="ok"),
    )
    assert lines == ["bad request: no messages to send"]


def test_mock_provider_complete_returns_reply(tmp_path: Path):
    lines = _run(
        tmp_path,
        LLM_CONFIG
        + """    let p = mock_provider("reply".to_string());
    match p.complete(config, "hi".to_string(), fake) {
        Ok(r) => println!("{}", r.text()),
        Err(e) => println!("err {}", describe(e)),
    }""",
        prelude=_fake_transport(reply="ok"),
    )
    assert lines == ["reply"]


def test_mock_llm_provider_rejects_empty_messages(tmp_path: Path):
    lines = _run(
        tmp_path,
        LLM_CONFIG
        + """    let p = mock_llm_provider("reply".to_string());
    let mut messages: Vec<Message> = Vec::new();
    match p.chat(config, messages, fake) {
        Ok(_) => println!("unexpected ok"),
        Err(e) => println!("{}", describe(e)),
    }""",
        prelude=_fake_transport(reply="ok"),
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
