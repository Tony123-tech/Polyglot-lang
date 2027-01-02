# std:collections

std:collections — small vector-backed containers.

Every container stores plain `Vec` values so the same code runs on the
Python and native backends without extra runtime support. A `Vec` is also
the only backing store here on purpose: a real hash table would need a
hasher, buckets and growth policy, and the point of this module is the
smallest correct container for a few hundred elements.

What that costs is stated per operation, because it is not uniform:
`push`/`enqueue`/`insert`-append are O(1) amortised, every lookup and every
removal is a linear scan, and `Queue::dequeue` shifts the whole vector
because `Vec` has no deque. Reach for the builtin `HashMap`/`HashSet` when
the collection is large; reach for these when order matters and it is small.

Naming: `Stack` and `Queue` hold `i64` and say so nowhere, `SetI64` and
`MapI64` name their payload because their names cannot be `Set` and `Map` —
the parser normalises those two to the builtin `HashSet`/`HashMap`.

## Public API

- `Stack` (struct)
- `Queue` (struct)
- `SetI64` (struct)
- `Counter` (struct)
- `dict_from_pairs` (fn)
- `setdefault` (fn)
- `MapI64` (struct)
- `map_from_pairs` (fn)
- `counter_from_names` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
