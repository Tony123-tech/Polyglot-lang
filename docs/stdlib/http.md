# std:http

std:http — the request/response shape of an HTTP call, with the transport left
to the caller.

What this module is: a request you can build, validate and describe, and a
response you can classify and read, plus the error contract between them. It
opens no socket, resolves no name and holds no credential. That is deliberate:
the four lanes (reference/Python, Rust/PyO3, C99, Zig) share exactly the host
seams `__fs_*` and `__time_*`, so a module that called a system HTTP client
directly would need one new seam per lane and would then be untestable without
a live server.

Every function that performs IO therefore takes

transport: fn(HttpRequest) -> Result<HttpResponse, HttpError>

A caller with a real client passes a closure over it; a test passes a literal
response; a lane with no network passes one that returns
`HttpError::UnsupportedBackend`. This module cannot tell the difference, so
every lane agrees by construction instead of by four implementations that
drift.

The error contract, stated once:

* `InvalidUrl`    — the url is not `http://` or `https://`, or names no host.
Detected by `validate`, before the transport is called.
* `InvalidRequest`— the method is not a known token, a header has an empty or
malformed name, or the timeout is not positive. Also detected before the
transport is called.
* `Transport`     — the transport itself failed. Its message is passed
through unchanged, so a transport must not put credentials in it.
* `Timeout`       — the transport reports that the request timed out. Kept
separate from `Transport` because it is the one failure worth retrying.
* `BadResponse`   — a response arrived but is not usable: a status outside
100..=599, which no HTTP server may send.
* `UnsupportedBackend` — this lane has no transport. Not a failure of the
request; the caller has to supply one or pick another lane.

Credentials: `describe_request` and `redacted_url` exist so a log line cannot
leak a key. `redacted_url` drops userinfo, the query string and the fragment,
because `?api_key=…` and `user:pass@` are common shapes, and
`is_sensitive_header` names the headers whose values are never rendered.
Nothing in this file prints a header value at all. On the Python side, wrap
an `Authorization` value or any header value with `security.sandbox.SecretDrop`
before logging or storing it.

Lane status: this module is pure Polyglot and builds wherever `text.chars()`
lowers — the reference Python lane today. The Zig lane has no lowering for
`.chars()` (see `zig-1` in docs/skipped-items.md), the same gap that keeps
`std:llm` off that lane.

## Public API

- `default_timeout_ms` (fn)
- `default_user_agent` (fn)
- `request` (fn)
- `get` (fn)
- `post` (fn)
- `put` (fn)
- `delete` (fn)
- `with_body` (fn)
- `set_header` (fn)
- `with_header` (fn)
- `with_json_body` (fn)
- `with_bearer` (fn)
- `with_timeout` (fn)
- `request_header` (fn)
- `has_header` (fn)
- `header_count` (fn)
- `body_len` (fn)
- `validate` (fn)
- `is_success` (fn)
- `is_redirect` (fn)
- `is_client_error` (fn)
- `is_server_error` (fn)
- `is_retryable_status` (fn)
- `status_class` (fn)
- `header` (fn)
- `body_text` (fn)
- `content_type` (fn)
- `should_retry` (fn)
- `send` (fn)
- `send_with_retry` (fn)
- `redacted_url` (fn)
- `is_sensitive_header` (fn)
- `describe_request` (fn)
- `describe_error` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
