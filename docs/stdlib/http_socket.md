# std:http_socket

std:http_socket — HTTP/1.1 written out by hand, over a bare TCP seam.

`http_urllib` borrows a HTTP client from the host. This module does not: it
splits the url itself, writes the request line and headers itself, and parses
the status line and headers itself. The host is asked for one thing only —
open a TCP connection, write these bytes, read until the peer closes — and it
knows nothing about HTTP.

That is why the seam is `__tcp_exchange(host, port, request, timeout_ms)`
rather than anything named after HTTP: the protocol lives on this side.

The message boundary is EOF. Every request this module sends carries
`Connection: close`, so a compliant server closes the socket when the message
is complete, and "read until the peer hangs up" is the whole framing rule.
A `Transfer-Encoding: chunked` body is decoded after the header block is
split off. A reply that carries both `Content-Length` and chunked encoding is
refused, because the two framing rules can disagree.

Scope, stated so nothing here is mistaken for more than it is:

* `http://` only. `https://` needs TLS — handshake, certificate
verification, record framing — which is a seam of its own, not a line of
Polyglot. Asking this transport for https fails as an invalid request
instead of quietly downgrading to plaintext.
* `GET` only. A request with a body needs `Content-Length` framing and a
different read loop; that is a separate change, and `POST` is refused by
name rather than half-supported.
* No redirects. A 3xx comes back as a response with its `Location` header,
exactly as `http_urllib` returns it, so the caller decides.
* No cookies, no authentication beyond whatever header the caller set, no
proxies, no HTTP/2, no IPv6 literals in the authority.

Lane status: reference lane only, for the same reason as `http_urllib` — the
`__tcp_exchange` seam exists in `backends/python/translator.py` and nowhere
else. The C99 backend refuses `std:http` itself and the Zig lane cannot lower
`String::chars()`, so neither builds this module at all.

## Public API

- `UrlParts` (struct)
- `HeadAndBody` (struct)
- `default_port` (fn)
- `parse_url` (fn)
- `host_header` (fn)
- `build_request` (fn)
- `split_head_body` (fn)
- `parse_status_line` (fn)
- `parse_header_block` (fn)
- `parse_reply` (fn)
- `exchange` (fn)
- `fetch` (fn)
- `socket_transport` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
