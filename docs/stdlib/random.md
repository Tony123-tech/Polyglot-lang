# std:random

std:random — deterministic Xoshiro256** generator.

The language has no `^`, `<<`, or `>>` operators, so XOR and shifts are
expressed through arithmetic that behaves identically on both backends.
All state transitions use wrapping `u64` arithmetic via `u128` casts.

## Public API

- `_wadd` (fn)
- `_wmul` (fn)
- `_xor` (fn)
- `_pow2` (fn)
- `_shl` (fn)
- `_shr` (fn)
- `_rotl` (fn)
- `_splitmix` (fn)
- `Rng` (struct)
- `seed_rng` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
