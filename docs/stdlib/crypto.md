# std:crypto

std:crypto — small byte helpers for protocol code.

This module has no cipher and no hash function. It provides constant-time
equality and XOR over bytes so callers can compare tags without an early
exit. Use a host library or a dedicated module when you need AES, TLS or a
hash.

## Public API

- `crypto_constant_time_eq_bytes` (fn)
- `crypto_constant_time_eq_string` (fn)
- `crypto_xor_bytes` (fn)
- `crypto_zero_bytes` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
