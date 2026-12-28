# std:llm

std:llm — chat-completion protocol layer, with the transport left to the caller.

What this module is: the request/response shape of an OpenAI-compatible chat
endpoint. It builds the request body, and it reads the reply the endpoint
sends back. That is all. It opens no socket, reads no environment variable and
holds no key of its own.

Why the transport is a parameter: the four lanes (reference/Python,
Rust/PyO3, C99, Zig) share the host seams `__fs_*` and `__time_*` and nothing
else, so a module that called a network primitive directly would have to add
one seam per lane and would then be untestable without a live endpoint. Every
function here that performs IO takes

transport: fn(String) -> Result<String, String>

which receives the request body and returns the response body. A caller that
already has an HTTP client passes a closure over it; a test passes a literal;
a lane with no network passes a closure that returns `Err`. Nothing in this
file knows the difference, so all four lanes agree by construction.

Implementation note, so the next reader does not "simplify" it back:
`String::push(char)` does not lower on the Python lane today (it reports
"unknown method or field" at run time), and a `Vec<char>` parameter does not
round-trip either. Text is therefore accumulated with `format!("{}{}", …)`
and characters are reached through the `text.chars()` view.

Lane status, stated rather than implied. `text.chars()` is proved by
`str_utils.poly` on the reference lane. The Zig lane has no lowering for it
and emits `text.chars()` verbatim, which Zig rejects with "no field or member
function named 'chars'", so this module runs on the reference Python lane
today and does not yet build on Zig. That is a backend gap, not a semantic
difference between lanes; it is recorded in docs/skipped-items.md.

Safety tiers, stated once so the names are not read as synonyms:

* `build_chat_request` never fails. It renders whatever it is given; a
message list that is empty is rendered as an empty array, because that is
what the wire format says and refusing here would move a request-shape
decision into a string builder.
* `parse_chat_response` is total: every input, including `""` and `"{}"`,
returns a value or an `LlmError`. It never panics and never returns a
half-filled response.
* `chat` and `complete` refuse an empty message list with
`LlmError::BadRequest` before any transport call is made, so a caller
cannot spend a request that the endpoint would reject.
* There is no `*_unchecked` variant in this module. A parse that would have
to guess is an error, and the error names what was missing.

## Public API

- `LlmError` (enum)
- `Message` (struct)
- `LlmConfig` (struct)
- `LlmResponse` (struct)
- `build_chat_request` (fn)
- `build_completion_request` (fn)
- `parse_count` (fn)
- `parse_chat_response` (fn)
- `chat` (fn)
- `chat_json` (fn)
- `complete` (fn)
- `chat_with_system` (fn)
- `describe` (fn)
- `chat_request` (fn)
- `chat_over_http` (fn)
- `complete_over_http` (fn)
- `OpenAiProvider` (struct)
- `OllamaProvider` (struct)
- `MockProvider` (struct)
- `MockLlmProvider` (struct)
- `mock_provider` (fn)
- `mock_llm_provider` (fn)
- `LlmStreamChunk` (struct)
- `parse_stream_chunk` (fn)
- `parse_stream_response` (fn)
- `parse_sse_chunk` (fn)
- `collect_stream_text` (fn)
- `build_stream_request` (fn)
- `build_chat_request_stream` (fn)
- `estimate_tokens` (fn)
- `estimate_message_tokens` (fn)
- `estimate_messages_tokens` (fn)
- `count_tokens` (fn)
- `token_estimate` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
