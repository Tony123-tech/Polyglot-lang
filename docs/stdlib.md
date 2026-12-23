# Bundled standard library

`include!("std:<name>");` adds a module from `stdlib/`. All modules are pure
`.poly` source and run on the Python and native backends. `std:prelude`
re-exports the common modules; `std:gui` stays opt-in.

| Module | Purpose |
| --- | --- |
| `math` | integer, float and number-theory helpers |
| `algo` | sorting, searching and sequence helpers |
| `str_utils` | string and Unicode-scalar helpers |
| `collections` | `Stack`, `Queue`, `SetI64`, `Counter`, `MapI64` |
| `iter` | reductions and adapters for `Iterator<i64>` |
| `numpy`, `linalg` | matrix and linear-algebra helpers |
| `random` | deterministic and host-seeded numbers |
| `time` | clock, sleep and `Duration` |
| `fs` | file helpers |
| `path` | lexical path helpers |
| `fmt` | `Display` and `Debug` traits |
| `gui` | drawing and widgets (opt-in) |

## Recent additions

`math`: `min_f64`, `max_f64`, `clamp_f64`, `sign_i64`, `is_even`, `is_odd`,
`factorial`, `fibonacci`, `is_power_of_two`, `next_power_of_two`,
`log2_floor`, `abs_diff`, `div_floor`, `mod_floor`, `isqrt`.

`str_utils`: `char_count`, `is_ascii_text`, `is_digit_text`, `is_alpha_text`,
`find_char_index`, `rfind_char_index`, `truncate_chars`, `words`,
`count_words`, `pad_center`, `remove_prefix`, `starts_with_any`.

`algo`: `merge_sorted`, `lower_bound`, `upper_bound`, `rotate_right`,
`take_values`, `drop_values`, `mean_f64`, `count_even`, `sum_squares`,
`partition`, `dedup_preserve`, `index_of_max`, `index_of_min`.

`collections`: `MapI64` keeps insertion order and offers `insert`, `get`,
`get_or`, `contains_key`, `remove`, `len`, `is_empty`, `keys`, `values` and
`to_pairs`. `Counter` gains `add_many`, `remove`, `values` and `merge`.
`map_from_pairs` and `counter_from_names` build the two types from input.

## Notes

- Functions that can fail return `Option`, not a sentinel. `factorial(21)`
  and `next_power_of_two` at overflow return `None`.
- `find_char_index` counts characters, not bytes, so a multi-byte character
  before the match still gives the expected index.
- `div_floor` and `mod_floor` round toward negative infinity, unlike `/` and
  `%`, and return `None` when the divisor is zero.
