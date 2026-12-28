# std:log

std:log — formatted log lines without a global logger.

Sensitive values: none of these functions redacts a credential. Redact a
value before passing it here; on the Python side `SecretDrop.__str__` returns
`<redacted>`.

## Public API

- `log_level_prefix` (fn)
- `log_debug` (fn)
- `log_info` (fn)
- `log_warn` (fn)
- `log_error` (fn)
- `log_key_value` (fn)
- `log_join_fields` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
