# std:http_client

std:http_client — one GET, over the framing parser and a real socket.

The layer below this one is split on purpose: `std:http_core` decides where a
message ends from bytes, `std:http_connection` owns the socket and the receive
loop, and this module holds the part that is policy — how a url becomes a
request, which headers a client adds, and which failures are worth naming
separately.

Scope, stated plainly: `http` only, GET only, no redirects, no content
decoding, no cookies, no TLS. Each of those is a layer, and each is missing
here rather than being half-present:

* `https` is refused by name, never downgraded.
* a 3xx is returned as a reply, never followed, so the caller keeps the
choice (and the Location header) instead of inheriting a policy.
* a compressed body would be returned compressed, so the request does not
ask for one: no `Accept-Encoding` is sent.
* `Connection: close` is sent, so a reply ends when the peer closes even
when it carries no framing headers. The parser still handles chunked and
keep-alive, because a server may ignore the request.

Failures are strings with a stable first word, so a caller can branch without
a second enum in its path:

"url: …"        the url is not something this module can request
"tls: …"        the url needs a TLS seam this lane does not have
"timeout"       connect or a recv exceeded the budget
"transport: …"  the socket failed
"protocol: …"   bytes arrived but are not a usable HTTP message

Nothing in an error message repeats a header value, so a key cannot leak into
a log through a failed request.

## Public API

- `Endpoint` (struct)
- `parse_url` (fn)
- `error_kind` (fn)
- `header_problem` (fn)
- `request_head` (fn)
- `get_head` (fn)
- `client_wrap` (fn)
- `get_with_timeout` (fn)
- `get` (fn)
- `post_text_with_timeout` (fn)
- `post_text` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
