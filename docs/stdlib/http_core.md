# std:http_core

std:http_core — the HTTP/1.1 framing machine, with no socket in it.

What this module is: a parser you push bytes into, and a request head you pull
bytes out of. It knows nothing about DNS, TCP, TLS or the filesystem, so it
runs the same way in a test that feeds one byte at a time and in a client that
feeds whatever `recv` returned.

The shape is deliberate. `std:http_socket` sends a request, waits for the
whole reply to finish, and then splits a string; that works only because the
transport has already decided where the reply ends. Here the parser decides:
it is told nothing about the connection, and it reports `MessageEnd` at the
one byte where the message ends, leaving any following bytes in its buffer for
the next message on the same keep-alive connection.

let mut parser = new_parser();
let mut events = parser.feed("HTTP/1.1 200 OK\r\n".to_string());
// events: Status(200, "OK"), NeedMoreInput
events = parser.feed("Content-Length: 2\r\n\r\nhi".to_string());
// events: Header, HeadersEnd, Body("hi"), MessageEnd

Framing rules, and what is refused:

* `Content-Length` frames the body. Two `Content-Length` headers with
different values are a `framing-conflict` failure, not a guess.
* `Transfer-Encoding: chunked` frames the body, with chunk extensions
ignored and trailers reported as `Trailer` events.
* Both at once is a `framing-conflict` failure. RFC 9112 lets a proxy
choose; a parser that is about to be trusted should instead refuse, since
this is the classic request-smuggling shape.
* Neither, on a response, means the body runs until the peer closes; the
caller signals that with `finish`.
* A status line that is not `HTTP/1.x` with a three-digit code, a header
line with no colon or with whitespace before the colon, an obsolete line
fold, a chunk size that is not hex, or a chunk not followed by CRLF are
all `protocol-error` failures.
* A header block, a single header line, or a body longer than the configured
limit fails with `too-large` instead of allocating without bound.

Event order is fixed: `Status`, then one `Header` per header line, then
`HeadersEnd`, then zero or more `Body` chunks, optionally `Trailer` events,
then `MessageEnd`. A `Failed` event, once emitted, is what every later `feed`
returns; the parser never recovers, because a caller that keeps reading after
a framing error is the bug this module exists to prevent.

Lane status: reference lane. `text.chars()` is the same gap as `std:http`,
`std:json_text` and `std:llm` (see `zig-1` in docs/skipped-items.md).

## Public API

- `HeaderPair` (struct)
- `StatusInfo` (struct)
- `Problem` (struct)
- `HttpEvent` (enum)
- `Parser` (struct)
- `new_parser` (fn)
- `new_parser_with_limits` (fn)
- `is_failure` (fn)
- `is_end` (fn)
- `event_name` (fn)
- `phase_name` (fn)
- `header_name_is` (fn)
- `header_value` (fn)
- `encode_request_head` (fn)
- `encode_chunk` (fn)
- `encode_last_chunk` (fn)
- `encode_chunked_body` (fn)
- `parse_content_length` (fn)
- `states_chunked` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
