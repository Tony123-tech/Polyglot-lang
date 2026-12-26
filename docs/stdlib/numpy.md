# std:numpy

std:numpy — a tiny dense 2-D array type in pure .poly.

`NdArray` stores a row-major `Vec<f64>` plus its shape. The API stays inside
the language subset so it behaves identically on both backends.

## Public API

- `NdArray` (struct)
- `zeros` (fn)
- `ones` (fn)
- `full` (fn)
- `eye` (fn)
- `identity` (fn)
- `from_vec` (fn)
- `from_slice` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
