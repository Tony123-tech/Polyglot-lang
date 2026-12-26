# std:time

std:time — wall-clock helpers, monotonic Instant, ms Duration, fixed-offset DateTime.
Scope: fixed-offset timezones only (no IANA tzdata, no calendar switching, no month arithmetic).
Duration stores signed milliseconds; checked_add/checked_mul guard against i64 overflow.
Host hooks (__time_now_ms, __time_now_ns, __time_monotonic_ms, __time_monotonic_ns)
are best-effort; unsupported lanes return UnsupportedBackend wrapped as TimeError.

## Public API

- `TimeError` (enum)
- `Duration` (struct)
- `Instant` (struct)
- `DateTime` (struct)
- `is_leap_year` (fn)
- `now_ms` (fn)
- `now_ns` (fn)
- `monotonic_ms` (fn)
- `monotonic_ns` (fn)
- `sleep_blocking_ms` (fn)
- `sleep_blocking_secs` (fn)
- `sleep_duration` (fn)
- `elapsed_ms` (fn)
- `elapsed_duration` (fn)
- `duration_ms` (fn)
- `duration_secs` (fn)
- `duration_mins` (fn)
- `duration_days` (fn)
- `format_duration` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
