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
    "complete",
    "chat_with_system",
    "describe",
)


def _run(tmp_path: Path, body: str) -> list[str]:
    """Run ``body`` as a program that includes std:llm; return stdout lines."""
    path = tmp_path / "llm_probe.poly"
    path.write_text(
        f'include!("std:llm");\n\nfn main() -> i64 {{\n{body}\n    0\n}}\n',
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
    assert "send: fn(String) -> Result<String, String>" in text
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
