# Native backend: known issues

- Requires cargo and rustc on PATH; CI skips slow native tests without them.
- Generated Rust names are unique per module; stdlib types such as `Instant`
  are aliased to avoid clashing with `std::time`.
