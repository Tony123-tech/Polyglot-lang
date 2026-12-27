# Troubleshooting

## Build failures

- Missing compiler: install the required backend toolchain (`gcc`, `clang`, `rustc`, `zig`).
- Permission errors: run from the project root and check file ownership.
- Stale cache: run `polyglot clean --all`.

## Test failures

- Flaky tests: rerun with `pytest -q` and fixed seed.
- Slow tests: use `pytest -m "not slow"`.
- Missing fixtures: check `tests/fixtures/README.md`.

## Runtime errors

- `E001`–`E019`: see `docs/error-codes.md`.
- Backend mismatch: run `polyglot doctor`.
- Network timeouts: set `HTTP_TIMEOUT` or use retry helpers.

## Getting help

- Open an issue with `polyglot doctor --json` output.
- Include the minimal repro and backend used.
EOF