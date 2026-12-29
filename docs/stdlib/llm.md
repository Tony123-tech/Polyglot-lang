# std:llm

std:llm — chat-completion protocol layer, with the transport left to the caller.

What this module is: the request/response shape of an OpenAI-compatible chat
endpoint, a small provider abstraction, and a strict SSE streaming reader. It
opens no socket, reads no environment variable and holds no key of its own.

Why the transport is a parameter: the four lanes share the host seams `__fs_*`
and `__time_*` and nothing else, so every IO operation takes a transport:

    transport: fn(String) -> Result<String, String>
    transport: fn(HttpRequest) -> Result<HttpResponse, HttpError>
    transport: fn(String) -> Result<Vec<String>, String>   (streaming pieces)

A caller with an HTTP client passes a closure over it; a test passes a literal;
a lane with no network passes one that returns `Err`. Nothing in this file
knows the difference, so all lanes agree by construction.

Implementation note, so the next reader does not "simplify" it back:
`String::push(char)` does not lower on the Python lane today, and a `Vec<char>`
parameter does not round-trip either. Text is therefore accumulated with
`format!("{}{}", …)` and characters are reached through the `text.chars()`
view.

Lane status, stated rather than implied. `text.chars()` is proved by
`str_utils.poly` on the reference lane. The Zig lane has no lowering for it
and emits `text.chars()` verbatim, which Zig rejects with "no field or member
function named 'chars'", so this module runs on the reference Python lane
today and does not yet build on Zig. That is a backend gap, not a semantic
difference between lanes; it is recorded in docs/skipped-items.md.

## Error model

Every failure is one `LlmError` variant carrying an `LlmErrorDetail`:

- `AuthError` — HTTP 401/403, authentication or API-key transport failure.
- `RateLimitError` — HTTP 429 or a rate-limit transport failure.
- `TimeoutError` — HTTP 408/504, a request timeout, or a stream timeout.
- `BackendUnavailable` — HTTP 5xx or another transport/backend failure.
- `InvalidRequest` — bad URL, empty messages, failed option/config validation.
- `MalformedResponse` — invalid or incomplete reply JSON, missing content.
- `StreamingError` — malformed stream chunk, cancelled stream, or stopped stream.

`LlmErrorDetail` exposes the message, optional HTTP status code, optional raw
provider message, and optional retry-after hint in milliseconds. Helpers:

- `error_kind`, `error_message`
- `error_status`, `error_status_code`
- `error_raw_message`, `error_raw_provider_message`
- `error_retry_after`, `error_retry_after_ms`
- `is_retryable_error`, `describe`

`describe` keeps the legacy `transport:`, `bad request:` and `bad response:`
prefixes for existing callers; `error_kind` distinguishes the seven variants.

## Completion options and retries

`CompletionOptions` holds temperature, top-p, max tokens, stop sequences, seed,
presence penalty and frequency penalty. Milli values are thousandths (`700` is
`0.7`). `validate_options` rejects out-of-range values with `InvalidRequest`
before any transport call. `LlmConfig::with_options`, the convenience
`with_temperature` / `with_top_p` / `with_max_tokens` / `with_stop` /
`with_seed` / `with_presence_penalty` / `with_frequency_penalty` methods, and
`apply_default_options` merge per-request settings over provider defaults.

Retries default to two attempts after the initial call (`retry_count = 2`) with
exponential backoff from 100 ms, capped at 30 s. `retry_delay_ms` computes the
delay; a `Retry-After` HTTP header or an error detail hint overrides the
exponential value. Authentication and invalid-request errors are never
retried. Use `with_retries`, `with_backoff_base`, `with_request_timeout`,
`with_stream_timeout`, `with_connect_timeout`, `with_proxy`,
`with_max_response_bytes` to adjust the limits. A response larger than the
limit fails with `MalformedResponse`.

Keys stay hidden in diagnostics: `mask_secret`, `LlmConfig::masked_key` and
`describe_config` show only a short prefix and suffix, and `describe_config`
redacts credentials in the endpoint URL.

## Tool calling

Define tools with `ToolDefinition` and attach them with `LlmConfig::with_tool`
or `with_tools`. A reply that requests tools exposes them through
`LlmResponse::tool_calls`, `first_tool_call`, `has_tool_calls` and
`tool_call_count`; each `ToolCall` keeps its id, function name and raw JSON
arguments. Helpers build the follow-up conversation:

- `tool_message`, `tool_result_message`
- `assistant_response_message`
- `append_tool_result`
- `continue_after_tool_call`

`MockProvider` also supports scripted tool calls without a network call.

## Streaming

`SseParser` reads SSE incrementally with `feed(piece)` and `finish()`. It
handles partial chunks, LF/CRLF/CR line endings, comments, multi-line data,
blank-line dispatch and `[DONE]`. `stream_chat` takes a transport that returns
received pieces and calls `on_chunk` for each chunk before reading the next.
`stream_over_http` works over an `HttpResponse` and emits chunks one by one.
Both accept a `StreamCancel` (cancelled by `cancel()`), enforce the configured
stream timeout, and stop when `on_chunk` returns `false`.

## Providers

`LlmProvider` is the common interface: `chat`, `complete`, `stream`,
`list_models`, `default_options` and `close`. Implementations:

- `OpenAiProvider` — OpenAI-compatible chat and `/models` endpoint.
- `OllamaProvider` — OpenAI-compatible endpoint for Ollama.
- `MockProvider`, `MockLlmProvider` — offline test providers with scripted
  replies, failures, tool calls and stream pieces.

`mock_provider`, `mock_llm_provider` and `mock_failing_provider` are shortcuts.

## Public API

- Errors: `LlmError`, `LlmErrorDetail`, `error_kind`, `error_message`,
  `error_status`, `error_status_code`, `error_raw_message`,
  `error_raw_provider_message`, `error_retry_after`, `error_retry_after_ms`,
  `is_retryable_error`, `describe`
- Messages and tools: `Message`, `ToolCall`, `ToolDefinition`,
  `tool_message`, `tool_result_message`, `assistant_response_message`,
  `append_tool_result`, `continue_after_tool_call`
- Options and config: `CompletionOptions`, `validate_options`,
  `apply_default_options`, `LlmConfig`, `mask_secret`, `describe_config`,
  `retry_delay_ms`
- Requests and replies: `build_chat_request`, `build_completion_request`,
  `parse_count`, `parse_chat_response`, `LlmResponse`
- Calls: `chat`, `chat_json`, `complete`, `chat_with_system`, `chat_request`,
  `models_request`, `chat_over_http`, `complete_over_http`
- Streaming: `LlmStreamChunk`, `StreamCancel`, `SseParser`,
  `parse_stream_chunk`, `parse_stream_response`, `parse_sse_chunk`,
  `collect_stream_text`, `build_stream_request`, `build_chat_request_stream`,
  `stream_chat`, `stream_over_http`
- Providers: `LlmProvider`, `OpenAiProvider`, `OllamaProvider`,
  `MockProvider`, `MockLlmProvider`, `mock_provider`, `mock_llm_provider`,
  `mock_failing_provider`, `list_models_via_http`
- Tokens: `estimate_tokens`, `estimate_message_tokens`,
  `estimate_messages_tokens`, `count_tokens`, `token_estimate`

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
