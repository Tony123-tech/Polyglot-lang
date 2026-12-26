# std:hash

std:hash — Hasher trait, seeded algorithms and collection keys (reference lane).

Canonical framing: u8/u16/u32/u64 little-endian; slices length-prefixed (u64 LE).
Default algorithm: SipHash-2-4 (non-cryptographic, seeded). FNV-1a available.

## Public API

- `fnv1a_64` (fn)
- `siphash_2_4_seed` (fn)
- `hash_string` (fn)
- `hash_u64` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
