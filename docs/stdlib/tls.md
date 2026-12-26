# std:tls

std:tls — text TLS client over the host socket seam.

`tls_exchange` is a one-shot connect, TLS handshake, write, read to EOF and
close. It uses the `__tls_exchange` seam, which exists on the Python lane.
Other lanes refuse the module with `unknown function`, as `std:http_connection`
does today.

## Public API

- `tls_exchange` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
