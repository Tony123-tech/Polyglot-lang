# std:http_connection

std:http_connection — a socket, a parser, and the loop that joins them.

`std:http_core` frames a message from bytes it is handed; this module is what
hands them over. It owns one connection (connect, send, recv, close) and one
parser, and it keeps the bytes that arrive after `MessageEnd` for the next
message instead of throwing them away, which is what a transport that reads to
EOF cannot do.

The loop, stated once:

send the request
repeat
feed whatever has arrived to the parser
handle its events until MessageEnd
if it needs more, recv again
until the message ends or the peer closes

A close in the middle of a message is not "an empty body": it is
`connection closed before the message ended`, unless the message had no
framing at all, in which case the close is exactly what ends it and
`http_core.finish` says so.


## Public API

- `Reply` (struct)
- `Connection` (struct)
- `open` (fn)
- `reply_from_text` (fn)
- `reply_header` (fn)
- `reply_trailer` (fn)
- `is_success` (fn)
- `is_redirect` (fn)
- `is_client_error` (fn)
- `is_server_error` (fn)
- `describe_reply` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
