# Security

## Reporting

See `SECURITY.md`.

## Practices

- Validate paths.
- Avoid `shell=True`.
- Use atomic writes.

## Sensitive values

- Wrap credentials in `security.sandbox.SecretDrop` before logging or storing
  them. `kind` and `length` describe the value, `is_dropped()` reports whether
  `drop()` ran, and `str()`/`format()` return `<redacted>`.
- `SecretDrop` zeroes only mutable containers: `bytearray`, writable
  `memoryview`, integer `array.array`, and lists of integers. Immutable values
  (`str`, `bytes`, `tuple`) are reported as not zeroizable.
- `std:http` `redacted_url` drops userinfo, the query string, and the fragment.
  `is_sensitive_header` covers `authorization`, `proxy-authorization`,
  `x-auth-token`, `api-key`, `x-api-key`, `cookie`, and `set-cookie`.
  `describe_request` never prints a header value.
- `std:selenium` `browser.debug_state()` prints no cookie or storage values;
  use `cookie.redacted()` or `browser.cookies_redacted()` for logs.
- `std:yaml` `sensitive_keys(entries)` lists keys whose lowercased name contains
  `key`, `secret`, or `token`. Warn before printing those values.
- Recommendations: `std:llm` `LlmConfig.key()`, `std:http` header values,
  `std:selenium` cookie/storage values, `std:io` password files, and
  `std:yaml` secret keys should be wrapped with `SecretDrop` on the Python side.
- Limit: the `.poly` `std:fmt` and `std:log` modules cannot detect a Python
  `SecretDrop`. Redact a value before passing it to them.

## Error and output disclosure

- Diagnostics replace absolute paths with a path relative to the working
  directory, or `<path>` when the path is outside it.
- Diagnostic text and JSON payloads redact values of sensitive environment
  variables, `key=value` credential assignments, and `Bearer` tokens.
- Full tracebacks appear only with `--verbose` or global `--debug`.
- `polyglot doctor` prints proxy names and CA-certificate presence only;
  `--json` masks proxy values and certificate paths.
- Local session telemetry is redacted for paths and disabled by
  `--disable-telemetry` or `POLYGLOT_DISABLE_TELEMETRY=1`. Nothing is sent.
- `polyglot upgrade --offline` sends no request; the normal request contains
  only the fixed PyPI package URL and no project data.
- `polyglot debug` call traces and `--replay` redact argument values whose names
  look sensitive (`password`, `secret`, `token`, `api_key`, `authorization`,
  `credential`, `cookie`, `private_key`).

## Hardware plans

`security/sandbox.py` emits declarative plans only. It does not enforce memory
protection, syscall filtering, protection keys, control-flow integrity or
speculation barriers.

The built-in sandbox is not an isolation boundary. Each plan documents its
limits through `explain()`, `native_requirements()` and `python_limitations()`.
See `SECURITY.md#hardware-plan-reference-modules` for the full table.
