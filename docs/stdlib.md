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
| `yaml` | flat YAML mappings and sequences of scalars |
| `llm` | chat-completion request/response protocol, transport left to the caller |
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
`to_pairs`. `Counter` has `add`, `add_many` (negative amounts subtract),
`remove`, `total`, `top_key`, `keys`, `values` and `merge`.
`map_from_pairs` and `counter_from_names` build the two types from input.

All five containers wrap a `Vec` and every lookup is a linear scan, so
`insert`, `get`, `contains` and `remove` are `O(n)`; `len`, `is_empty` and
`to_vec` are `O(1)`/`O(n)` copies. `Queue::dequeue` is `O(n)` because it shifts
the remaining elements rather than keeping a head index — fine for the short
queues this module is for, not for a long-lived work queue.

`dict_from_pairs` returns the built-in `HashMap`, not a type from this module.
The parser lowers `{k => v for … in …}` onto it, so it has to exist even though
`HashMap` is built in; `map_from_pairs` is the ordered, `Vec`-backed
counterpart for `MapI64`.

`SetI64` and `MapI64` carry the `I64` suffix because `Set` and `Map` are
already parser aliases for the built-in `HashSet` and `HashMap`; `Stack` and
`Queue` hold `i64` too but their names were free.

## `yaml`

`yaml` reads the shape of YAML that config files use — a mapping, or a block
sequence of scalars, one entry per line — and returns canonical text.
`parse_map` gives `Vec<Entry>` in file order, `parse_seq` gives `Vec<String>`,
`lookup`/`has_key` answer for a key (last occurrence wins), and
`stringify_entries`/`stringify_seq` write the canonical form back.
`parse_scalar` normalises one value: `+007` and `007` become `7`, `-0` becomes
`0`, `TRUE` becomes `true`, `~`/`null`/`NULL` become `null`, quoted strings are
unescaped (`\\`, `\"`, `\/`, `\n`, `\t`, `\r`; `''` for a quote in a
single-quoted scalar), and anything that is not all digits with an optional sign
stays a string — floats are not parsed.

It refuses rather than guesses, and names the line: indentation of any kind,
tab indentation, a key with no value (nested mappings), a sequence inside a
mapping, `{}`/`[]` flow collections, `&`/`*` anchors, `!!` tags, `|`/`>`
block scalars, `---`/`...` document markers, unknown escapes, and integers
outside `i64` (`-9223372036854775808` is accepted; `9223372036854775808` is
not). Comments are whole-line `#` only; there is no inline comment stripping,
so `a: b # c` keeps `# c` as part of the value.

## `llm`

`llm` is the request/response shape of an OpenAI-compatible chat endpoint, with
the transport left outside the language. Every function that performs IO takes

```poly
send: fn(String) -> Result<String, String>
```

which receives the request body and returns the response body — a caller with an
HTTP client passes a closure over it, a test passes a literal, a lane with no
network passes one that returns `Err`. The module opens no socket, reads no
environment variable and holds no key of its own.

`Message::system`/`user`/`assistant` build the roles; `LlmConfig::new` then
`with_key`, `with_temperature(milli)` (thousandths of a unit, so `1000` is `1.0`
and no float formatter can round `1.005` down) and `with_max_tokens` describe the
call. `build_chat_request` and `build_completion_request` render the body and
never fail; `parse_chat_response` is total — every input, including `""` and
`"{}"`, returns a value or an `LlmError`, never a half-filled response.

`LlmError` separates three failures a caller handles differently:
`Transport(String)` when `send` itself failed, `BadResponse(String)` when the
body arrived but did not parse or carried an error object, and `BadRequest(String)`
when the request was refused before `send` was called — an empty message list, for
instance, so a caller cannot spend a request the endpoint would reject.
`LlmResponse::truncated()` reports `finish_reason` of `length`, so a reply cut off
at the token limit is not read as complete.

Lane status: this module runs on the reference (Python) lane today. The Zig lane
has no lowering for `text.chars()` and fails to compile it — recorded as `zig-1`
in `docs/skipped-items.md`. Because the transport is a parameter and not a seam,
nothing in this module assumes a network: the gap above is the only thing between
`llm` and the Zig lane.

## Notes

- Functions that can fail return `Option`, not a sentinel. `factorial(21)`
  and `next_power_of_two` at overflow return `None`.
- `find_char_index` counts characters, not bytes, so a multi-byte character
  before the match still gives the expected index.
- `div_floor` and `mod_floor` round toward negative infinity, unlike `/` and
  `%`, and return `None` when the divisor is zero.
