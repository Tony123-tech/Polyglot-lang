# std:prelude

std:prelude — the core standard library in one include.

`std:gui` is deliberately not here: its font table and widget tree are
opt-in, so a program that does not draw does not pay for them.

Includes are deduplicated by resolved path, so including `std:numpy` and
then `std:prelude` (or the other way round) defines `NdArray` only once.

## Public API

No public items declared.

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
