# Testing

## Running

```sh
pytest -q
```

## Markers

- `slow`: long-running tests.
- `integration`: network tests.

## Writing tests

- Use `test_<module>_<function>_<behavior>`.
- Add regression tests for bug fixes.
EOF