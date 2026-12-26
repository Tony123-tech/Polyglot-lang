# std:tcp

std:tcp — text TCP client over the host socket seams.

`tcp_exchange` is a one-shot connect, write, read to EOF and close. It uses
the `__tcp_exchange` seam, which exists on the Python and Rust lanes.

`TcpConnection` exposes the step-by-step seams (`__tcp_connect`,
`__tcp_send`, `__tcp_recv`, `__tcp_close`). Those exist on the Python lane.
Other lanes refuse the module with `unknown function`, as `std:http_connection`
does today.

## Public API

- `tcp_exchange` (fn)
- `TcpConnection` (struct)
- `tcp_open` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
