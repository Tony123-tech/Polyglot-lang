# std:http_urllib

std:http_urllib — the reference lane's transport for `std:http`.

`std:http` deliberately has no socket: it takes a transport as a parameter so
the four lanes can agree without four implementations. This module is the one
implementation there is today, for the reference (Python) lane, and it is the
only file in the standard library that reaches for a host seam to talk to the
network.

What it adds on top of the seam:

* validation, so a malformed request never leaves the process (`std:http`
owns the rules; this module just asks them first);
* the envelope, decoded back into a real `HttpResponse` — status, headers
and a body that may contain anything, including blank lines;
* the error mapping the seam cannot do alone: the seam reports exactly
"timeout" for a timeout, and every other failure becomes
`HttpError::Transport`.

Non-2xx is not an error here. A 404 or a 500 is a response the caller asked
for and may want to read, so it comes back as `Ok` with that status; only a
failure to get a reply at all is an `Err`.

Redirects are returned, not followed: a 3xx is a response. That is a policy
decision made once, in the transport, rather than left to each caller.

Lane status: reference lane only. The seam `__http_send` exists in
`backends/python/translator.py`; the native lane has a stub that returns an
error, and the C99 and Zig lanes do not have the seam at all, so they do not
build this module. `docs/skipped-items.md` records it as `http-1`.

## Public API

- `parse_envelope` (fn)
- `send_request` (fn)
- `transport` (fn)
- `send_request_with_retry` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
