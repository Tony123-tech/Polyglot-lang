# C99 backend: known issues

- Tier 3 subset: scalars, strings, local collections, structs and range loops.
- Uses unchecked indexing in generated C; tsan/asan tests run in the slow lane.
