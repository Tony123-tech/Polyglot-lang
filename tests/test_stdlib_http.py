"""Tests for ``std:http``, the request/response layer with an injected transport.

Every test runs a real Polyglot program through the reference lane and reads its
stdout, so the assertions describe observable behaviour rather than the shape of
the implementation. No test opens a socket: the transport is always a Polyglot
closure declared inside the test program, which is also what proves the module's
central claim — that it never needs one to be exercised.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

from backends.python.translator import compile_rust
from compiler.core.ast_nodes import FnDecl
from compiler.core.include_expander import load_program

ROOT = Path(__file__).resolve().parent.parent
STDLIB = ROOT / "stdlib"
HTTP_SOURCE = STDLIB / "http.poly"

PUBLIC_FUNCTIONS = (
    "default_timeout_ms",
    "default_user_agent",
    "request",
    "get",
    "post",
    "put",
    "delete",
    "with_body",
    "set_header",
    "with_header",
    "with_json_body",
    "with_bearer",
    "with_timeout",
    "request_header",
    "has_header",
    "header_count",
    "body_len",
    "validate",
    "is_success",
    "is_redirect",
    "is_client_error",
    "is_server_error",
    "is_retryable_status",
    "status_class",
    "header",
    "body_text",
    "content_type",
    "should_retry",
    "send",
    "send_with_retry",
    "redacted_url",
    "is_sensitive_header",
    "describe_request",
    "describe_error",
)


def _run(tmp_path: Path, body: str, prelude: str = "") -> list[str]:
    """Run ``body`` as a program that includes std:http; return stdout lines.

    ``prelude`` holds top-level functions. A closure body may not carry
    statements on the reference lane, so anything longer than one expression is
    named as a function and called from the closure.
    """
    path = tmp_path / "http_probe.poly"
    path.write_text(
        f'include!("std:http");\n\n{prelude}\nfn main() -> i64 {{\n{body}\n    0\n}}\n',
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
    path = tmp_path / "http_module.poly"
    path.write_text(
        f'include!("std:http");\n\nfn main() -> i64 {{\n{body}\n    0\n}}\n',
        encoding="utf-8",
    )
    return path


# A transport that answers 200 and echoes the method, for tests that need one.
OK_TRANSPORT = """
    let fake = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse { status: 200, headers: Vec::new(), body: r.method })
    };
"""


# ---------------------------------------------------------------------------
# Source, inclusion and public surface
# ---------------------------------------------------------------------------


def test_source_states_the_transport_contract():
    text = HTTP_SOURCE.read_text(encoding="utf-8")
    assert text.startswith("// std:http — the request/response shape")
    assert "transport: fn(HttpRequest) -> Result<HttpResponse, HttpError>" in text
    # The seams a real socket would need must not be reached for.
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
# Building a request
# ---------------------------------------------------------------------------


def test_the_verbs_set_method_and_url(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    println!("{} {}", get("https://a.test/x".to_string()).method, get("https://a.test/x".to_string()).url);
    println!("{}", post("https://a.test/x".to_string(), "b".to_string()).method);
    println!("{}", put("https://a.test/x".to_string(), "b".to_string()).method);
    println!("{}", delete("https://a.test/x".to_string()).method);
""",
    )
    assert lines[0] == "GET https://a.test/x"
    assert lines[1] == "POST"
    assert lines[2] == "PUT"
    assert lines[3] == "DELETE"


def test_a_new_request_carries_the_defaults(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let built = get("https://a.test/x".to_string());
    println!("{}", built.timeout_ms);
    println!("{}", request_header(built.clone(), "User-Agent".to_string()).unwrap());
    println!("{}", built.body.is_none());
""",
    )
    assert lines[0] == "30000"
    assert lines[1] == "polyglot-http/0.1"
    assert lines[2] == "true"


def test_the_method_is_normalised_to_upper_case(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    println!("{}", request("get", "https://a.test/x".to_string()).method);
    println!("{}", request("PoSt", "https://a.test/x".to_string()).method);
""",
    )
    assert lines == ["GET", "POST"]


def test_with_header_appends_and_keeps_duplicates(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let built = with_header(
        with_header(get("https://a.test/x".to_string()), "x-a".to_string(), "1".to_string()),
        "x-b".to_string(),
        "2".to_string(),
    );
    println!("{}", header_count(built));
""",
    )
    # user-agent plus the two the caller added.
    assert lines == ["3"]


def test_set_header_replaces_instead_of_appending(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let built = with_json_body(
        set_header(get("https://a.test/x".to_string()), "content-type".to_string(), "text/plain".to_string()),
        "{}".to_string(),
    );
    println!("{}", header_count(built.clone()));
    println!("{}", request_header(built, "content-type".to_string()).unwrap());
""",
    )
    assert lines == ["2", "application/json"]


def test_with_json_body_sets_body_and_content_type(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let built = with_json_body(post("https://a.test/x".to_string(), "".to_string()), "{\\"a\\":1}".to_string());
    println!("{}", body_len(built.clone()));
    println!("{}", request_header(built, "Content-Type".to_string()).unwrap());
""",
    )
    assert lines == ["7", "application/json"]


def test_with_body_and_body_len(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let empty = get("https://a.test/x".to_string());
    println!("{}", body_len(empty.clone()));
    println!("{}", body_len(with_body(empty, "hello".to_string())));
""",
    )
    assert lines == ["0", "5"]


def test_with_bearer_sets_an_authorization_header(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let built = with_bearer(get("https://a.test/x".to_string()), "t0ken".to_string());
    println!("{}", request_header(built, "authorization".to_string()).unwrap());
    println!("{}", is_sensitive_header("Authorization".to_string()));
""",
    )
    assert lines == ["Bearer t0ken", "true"]


def test_request_header_is_case_insensitive_and_reports_absence(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let built = with_header(get("https://a.test/x".to_string()), "X-Trace".to_string(), "abc".to_string());
    println!("{}", request_header(built.clone(), "x-trace".to_string()).unwrap());
    println!("{}", request_header(built.clone(), "X-TRACE".to_string()).unwrap());
    println!("{}", request_header(built.clone(), "x-missing".to_string()).is_none());
    println!("{}", has_header(built, "X-Trace".to_string()));
""",
    )
    assert lines == ["abc", "abc", "true", "true"]


def test_with_timeout_replaces_the_default(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    println!("{}", with_timeout(get("https://a.test/x".to_string()), 1500).timeout_ms);
""",
    )
    assert lines == ["1500"]


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _validation(tmp_path: Path, expression: str) -> str:
    lines = _run(
        tmp_path,
        f"""
    match {expression} {{
        Ok(fine) => println!("ok {{}}", fine.method),
        Err(problem) => println!("{{}}", describe_error(problem)),
    }}
""",
    )
    return lines[0]


def test_a_well_formed_request_validates(tmp_path: Path):
    assert (
        _validation(tmp_path, 'validate(get("https://a.test/x".to_string()))')
        == "ok GET"
    )


def test_an_empty_url_is_rejected(tmp_path: Path):
    assert (
        _validation(tmp_path, 'validate(get("   ".to_string()))')
        == "invalid url: the url is empty"
    )


def test_only_http_and_https_are_accepted(tmp_path: Path):
    message = _validation(tmp_path, 'validate(get("ftp://a.test/x".to_string()))')
    assert (
        message == "invalid url: only http and https urls are supported: ftp://a.test/x"
    )


def test_a_url_without_a_host_is_rejected(tmp_path: Path):
    assert (
        _validation(tmp_path, 'validate(get("https://".to_string()))')
        == "invalid url: the url names no host"
    )


def test_a_host_with_a_space_is_rejected(tmp_path: Path):
    assert (
        _validation(tmp_path, 'validate(get("https://a b/x".to_string()))')
        == "invalid url: the host contains a space"
    )


def test_an_unknown_method_is_rejected(tmp_path: Path):
    message = _validation(
        tmp_path, 'validate(request("FETCH", "https://a.test/x".to_string()))'
    )
    assert message == "invalid request: unknown method: FETCH"


def test_a_non_positive_timeout_is_rejected(tmp_path: Path):
    message = _validation(
        tmp_path,
        'validate(with_timeout(get("https://a.test/x".to_string()), 0))',
    )
    assert message == "invalid request: the timeout must be positive"


def test_a_malformed_header_name_is_rejected(tmp_path: Path):
    message = _validation(
        tmp_path,
        'validate(with_header(get("https://a.test/x".to_string()), "bad name".to_string(), "v".to_string()))',
    )
    assert message == "invalid request: malformed header name: bad name"


def test_an_empty_header_name_is_rejected(tmp_path: Path):
    message = _validation(
        tmp_path,
        'validate(with_header(get("https://a.test/x".to_string()), "".to_string(), "v".to_string()))',
    )
    assert message == "invalid request: malformed header name: "


# ---------------------------------------------------------------------------
# Status classification
# ---------------------------------------------------------------------------


def test_the_status_classes_are_complete(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let mut codes: Vec<i64> = Vec::new();
    codes.push(99);
    codes.push(100);
    codes.push(200);
    codes.push(204);
    codes.push(301);
    codes.push(404);
    codes.push(429);
    codes.push(500);
    codes.push(599);
    codes.push(600);
    for code in codes {
        println!("{} {}", code, status_class(code));
    }
""",
    )
    assert lines == [
        "99 invalid",
        "100 1xx",
        "200 2xx",
        "204 2xx",
        "301 3xx",
        "404 4xx",
        "429 4xx",
        "500 5xx",
        "599 5xx",
        "600 invalid",
    ]


def test_the_success_and_error_ranges(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    println!("{} {}", is_success(200), is_success(204));
    println!("{} {}", is_success(299), is_success(300));
    println!("{} {}", is_redirect(301), is_redirect(300));
    println!("{} {}", is_client_error(404), is_client_error(500));
    println!("{} {}", is_server_error(500), is_server_error(599));
""",
    )
    assert lines == [
        "true true",
        "true false",
        "true true",
        "true false",
        "true true",
    ]


def test_only_429_and_5xx_are_retryable_statuses(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let mut codes: Vec<i64> = Vec::new();
    codes.push(200);
    codes.push(301);
    codes.push(400);
    codes.push(401);
    codes.push(404);
    codes.push(408);
    codes.push(429);
    codes.push(500);
    codes.push(503);
    for code in codes {
        println!("{} {}", code, is_retryable_status(code));
    }
""",
    )
    assert lines == [
        "200 false",
        "301 false",
        "400 false",
        "401 false",
        "404 false",
        "408 false",
        "429 true",
        "500 true",
        "503 true",
    ]


def test_should_retry_names_the_transport_failures(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    println!("{}", should_retry(HttpError::Timeout));
    println!("{}", should_retry(HttpError::Transport("reset".to_string())));
    println!("{}", should_retry(HttpError::InvalidUrl("x".to_string())));
    println!("{}", should_retry(HttpError::InvalidRequest("x".to_string())));
    println!("{}", should_retry(HttpError::BadResponse("x".to_string())));
    println!("{}", should_retry(HttpError::UnsupportedBackend));
""",
    )
    assert lines == ["true", "true", "false", "false", "false", "false"]


# ---------------------------------------------------------------------------
# Sending
# ---------------------------------------------------------------------------


def test_send_returns_what_the_transport_answered(tmp_path: Path):
    lines = _run(
        tmp_path,
        OK_TRANSPORT
        + """
    match send(get("https://a.test/x".to_string()), fake) {
        Ok(response) => println!("{} {}", response.status, response.body),
        Err(problem) => println!("{}", describe_error(problem)),
    }
""",
    )
    assert lines == ["200 GET"]


def test_send_surfaces_a_transport_failure_unchanged(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let failing = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Err(HttpError::Transport("connection reset".to_string()))
    };
    match send(get("https://a.test/x".to_string()), failing) {
        Ok(response) => println!("{}", response.status),
        Err(problem) => println!("{}", describe_error(problem)),
    }
""",
    )
    assert lines == ["transport: connection reset"]


def test_send_rejects_a_status_no_server_may_send(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let broken = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse { status: 999, headers: Vec::new(), body: "".to_string() })
    };
    match send(get("https://a.test/x".to_string()), broken) {
        Ok(response) => println!("ok {}", response.status),
        Err(problem) => println!("{}", describe_error(problem)),
    }
""",
    )
    assert lines == ["bad response: status 999 is outside 100..=599"]


def test_send_validates_before_it_reaches_the_transport(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let counting = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse { status: 200, headers: Vec::new(), body: "called".to_string() })
    };
    match send(get("not-a-url".to_string()), counting) {
        Ok(response) => println!("called {}", response.body),
        Err(problem) => println!("{}", describe_error(problem)),
    }
""",
    )
    assert lines == ["invalid url: only http and https urls are supported: not-a-url"]


def test_send_keeps_a_429_as_a_response_rather_than_an_error(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let limited = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse { status: 429, headers: Vec::new(), body: "slow down".to_string() })
    };
    match send(get("https://a.test/x".to_string()), limited) {
        Ok(response) => println!("{} {}", response.status, body_text(response)),
        Err(problem) => println!("{}", describe_error(problem)),
    }
""",
    )
    assert lines == ["429 slow down"]


# ---------------------------------------------------------------------------
# Retrying
# ---------------------------------------------------------------------------


def test_send_with_retry_returns_a_success(tmp_path: Path):
    lines = _run(
        tmp_path,
        OK_TRANSPORT
        + """
    match send_with_retry(get("https://a.test/x".to_string()), 3, fake) {
        Ok(response) => println!("{}", response.status),
        Err(problem) => println!("{}", describe_error(problem)),
    }
""",
    )
    assert lines == ["200"]


def test_send_with_retry_gives_up_on_a_permanent_timeout(tmp_path: Path):
    """A deterministic transport fails the same way every time, so the loop must
    stop at `attempts` rather than spin."""
    lines = _run(
        tmp_path,
        """
    let slow = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Err(HttpError::Timeout)
    };
    match send_with_retry(get("https://a.test/x".to_string()), 3, slow) {
        Ok(response) => println!("{}", response.status),
        Err(problem) => println!("{}", describe_error(problem)),
    }
""",
    )
    assert lines == ["the request timed out"]


def test_send_with_retry_does_not_retry_a_client_error(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let refused = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(HttpResponse { status: 400, headers: Vec::new(), body: "bad".to_string() })
    };
    match send_with_retry(get("https://a.test/x".to_string()), 5, refused) {
        Ok(response) => println!("{}", response.status),
        Err(problem) => println!("{}", describe_error(problem)),
    }
""",
    )
    assert lines == ["400"]


def test_send_with_retry_treats_zero_attempts_as_one(tmp_path: Path):
    lines = _run(
        tmp_path,
        OK_TRANSPORT
        + """
    match send_with_retry(get("https://a.test/x".to_string()), 0, fake) {
        Ok(response) => println!("{}", response.status),
        Err(problem) => println!("{}", describe_error(problem)),
    }
""",
    )
    assert lines == ["200"]


# ---------------------------------------------------------------------------
# Responses
# ---------------------------------------------------------------------------


def test_response_headers_are_case_insensitive(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let payload = |r: HttpRequest| -> Result<HttpResponse, HttpError> {
        Ok(json_response())
    };
    match send(get("https://a.test/x".to_string()), payload) {
        Ok(response) => {
            println!("{}", content_type(response.clone()).unwrap());
            println!("{}", header(response.clone(), "content-type".to_string()).unwrap());
            println!("{}", header(response.clone(), "x-missing".to_string()).is_none());
            println!("{}", body_text(response));
        }
        Err(problem) => println!("{}", describe_error(problem)),
    }
""",
        prelude="""
fn json_response() -> HttpResponse {
    let mut headers: Vec<Header> = Vec::new();
    headers.push(Header {
        name: "Content-Type".to_string(),
        value: "application/json".to_string(),
    });
    HttpResponse { status: 200, headers: headers, body: "{}".to_string() }
}
""",
    )
    assert lines == ["application/json", "application/json", "true", "{}"]


# ---------------------------------------------------------------------------
# Describing without leaking
# ---------------------------------------------------------------------------


def test_redacted_url_drops_the_query_string(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    println!("{}", redacted_url("https://a.test/v1/chat?api_key=secret".to_string()));
    println!("{}", redacted_url("https://a.test/v1/chat".to_string()));
    println!("{}", redacted_url("https://user:pass@a.test/v1/chat#frag".to_string()));
    println!("{}", redacted_url("https://a.test/u@x?q=1#frag".to_string()));
""",
    )
    assert lines == [
        "https://a.test/v1/chat",
        "https://a.test/v1/chat",
        "https://a.test/v1/chat",
        "https://a.test/u@x",
    ]


def test_describe_request_never_prints_a_credential(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    let built = with_bearer(
        with_json_body(
            post("https://a.test/v1/chat?api_key=secret".to_string(), "".to_string()),
            "{}".to_string(),
        ),
        "t0ken".to_string(),
    );
    println!("{}", describe_request(built));
""",
    )
    line = lines[0]
    assert (
        line
        == "POST https://a.test/v1/chat (timeout 30000 ms, 3 headers, body 2 chars)"
    )
    assert "secret" not in line
    assert "t0ken" not in line


def test_sensitive_header_names_are_named(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    println!("{}", is_sensitive_header("Authorization".to_string()));
    println!("{}", is_sensitive_header("X-Api-Key".to_string()));
    println!("{}", is_sensitive_header("Cookie".to_string()));
    println!("{}", is_sensitive_header("Content-Type".to_string()));
    println!("{}", is_sensitive_header("X-Trace".to_string()));
    println!("{}", is_sensitive_header("X-Auth-Token".to_string()));
    println!("{}", is_sensitive_header("Proxy-Authorization".to_string()));
    println!("{}", is_sensitive_header("Set-Cookie".to_string()));
""",
    )
    assert lines == [
        "true",
        "true",
        "true",
        "false",
        "false",
        "true",
        "true",
        "true",
    ]


def test_describe_covers_every_error_variant(tmp_path: Path):
    lines = _run(
        tmp_path,
        """
    println!("{}", describe_error(HttpError::InvalidUrl("x".to_string())));
    println!("{}", describe_error(HttpError::InvalidRequest("x".to_string())));
    println!("{}", describe_error(HttpError::Transport("x".to_string())));
    println!("{}", describe_error(HttpError::Timeout));
    println!("{}", describe_error(HttpError::BadResponse("x".to_string())));
    println!("{}", describe_error(HttpError::UnsupportedBackend));
""",
    )
    assert lines == [
        "invalid url: x",
        "invalid request: x",
        "transport: x",
        "the request timed out",
        "bad response: x",
        "this backend has no http transport",
    ]


# ---- the native lane -------------------------------------------------------


def test_native_codegen_keeps_the_enum_error(tmp_path: Path):
    """`Result<_, HttpError>` stays typed on the native lane.

    Collapsing it to `PyResult` would throw the variant away, and `std:http`
    dispatches on the variant (`describe_error`, `should_retry`). So the inner
    function keeps `std::result::Result<.., HttpError>`, the exported name is a
    wrapper, and the enum carries the `PyErr` conversion.
    """
    from backends.rust.codegen import RustCodegen

    path = tmp_path / "http_native.poly"
    path.write_text(
        'include!("std:http");\n\nfn main() -> i64 {\n    0\n}\n',
        encoding="utf-8",
    )
    source = RustCodegen("http_native").generate(load_program(str(path)))
    assert "std::result::Result<HttpRequest, HttpError>" in source
    assert "impl From<HttpError> for pyo3::PyErr {" in source
    assert "fn __poly_HttpError_text(" in source
    # The exported name is the wrapper, the typed one is the body.
    assert "fn __polyglot_result_validate(" in source
    assert "fn validate(" in source
    assert ".map_err(pyo3::PyErr::from)" in source


@pytest.mark.native
def test_native_lane_validates_and_describes(native_backend):
    """The same calls, compiled by cargo: variant dispatch and messages match."""
    source = """
include!("std:http");

fn nv_accept() -> String {
    match validate(get("http://example.com/a?b=1")) {
        Ok(good) => good.url,
        Err(error) => describe_error(error),
    }
}

fn nv_reject() -> String {
    match validate(get("ftp://example.com/")) {
        Ok(good) => good.url,
        Err(error) => describe_error(error),
    }
}

fn nv_retry() -> bool {
    match validate(get("http://example.com/")) {
        Ok(_good) => false,
        Err(error) => should_retry(error),
    }
}

fn main() -> i64 {
    0
}
"""
    path = ROOT / "http_native_probe.poly"
    namespace = native_backend.compile(load_program(_write(path, source)))
    try:
        assert namespace["nv_accept"]() == "http://example.com/a?b=1"
        assert namespace["nv_reject"]().startswith("invalid url:")
        assert namespace["nv_retry"]() is False
    finally:
        path.unlink(missing_ok=True)


def _write(path: Path, source: str) -> str:
    path.write_text(source, encoding="utf-8")
    return str(path)
