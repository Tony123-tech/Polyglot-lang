# std:iter_fn

std:iter_fn — the iterator helpers that take the rule as a `fn` value.

Kept out of `std:iter` on purpose: that module is the surface every backend
can run, and wasm has no lowering for a function-typed parameter. A caller
that includes this module is asking for python, c99 and zig.

## Public API

- `fold` (fn)
- `map` (fn)
- `filter` (fn)
- `any` (fn)
- `all` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
