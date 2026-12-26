# std:json_text

std:json_text — a strict JSON reader and writer, in Polyglot.

`json::` is the host bridge (Python's own `json`), which is why this module
has its own name: the qualified name `json::parse` resolves to that bridge
before any bundled file is consulted, so a parser living in `stdlib/json.poly`
is unreachable through `json::`. This module is the real parser, written in
the language, and it is reachable as `json_text::`.

Strict means exactly RFC 8259, because the caller is usually about to trust
the result:

{"name": "polyglot", "tags": ["compiler", "json"], "n": 3, "ok": true}

* A trailing comma is an error, in an array and in an object alike.
* A number keeps its source text. `1e3` and `1000` are different `Number`
payloads that both read as 1000.0; nothing rounds on the way in.
* `NaN`, `Infinity`, `+1`, `.5`, `01` and `1.` are errors.
* A control character below U+0020 inside a string is an error.
* A `\u` escape is decoded, surrogate pairs included; a lone surrogate is
an error. This is what the `__chr` host seam is for.
* Nesting is bounded at `MAX_DEPTH`.
* Duplicate keys are kept: `get` answers the first, `keys` lists them all.

Lane status: reference lane only. `\u` decoding needs `__chr`, which exists in
`backends/python/translator.py` and nowhere else; the C99 and Zig lanes cannot
lower `String::chars()` either.

Complexity: `parse` is one pass; `stringify` concatenates, so it is O(n²) in
its output size. Documents here are messages, not databases.

## Public API

- `Pair` (struct)
- `Json` (enum)
- `parse` (fn)
- `stringify` (fn)
- `get` (fn)
- `at` (fn)
- `keys` (fn)
- `value_name` (fn)
- `is_null` (fn)
- `as_bool` (fn)
- `as_text` (fn)
- `as_i64` (fn)
- `as_f64` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
