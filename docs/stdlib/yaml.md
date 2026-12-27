# std:yaml

std:yaml — flat, line-oriented YAML.

This reads the shape of YAML that config files in this project actually use,
not the specification. A document is either a mapping or a block sequence of
scalars, one entry per line:

# comment
name: polyglot
port: 8080
strict: true

or

- alpha
- 42
- "quoted: value"

Scalars are normalised on the way out: integers lose a leading `+` and
leading zeros (`+007` and `7` both become `7`), `true`/`false` are
lowercased, `~`, `null`, `Null` and `NULL` all become `null`, and quoted
strings are unescaped. Everything is returned as canonical text; nothing here
builds a typed tree.

What it refuses, naming the line: indentation of any kind, tab indentation,
nested mappings, sequences under a key, flow collections (`{}`, `[]`),
anchors (`&`, `*`), tags (`!!`), block scalars (`|`, `>`), multiple
documents (`---`, `...`), and unknown escape sequences. Refusing is
deliberate: a reader that silently keeps a nested block as one opaque string
hands the caller a document that looks parsed and is not.

The mapping form returns `Vec<Entry>`, not a `Document` wrapper: a method
call on a struct that came back through `Result` does not lower reliably on
the Python lane today, so the container here is a plain `Vec`, whose methods
already work everywhere. Free functions (`lookup`, `has_key`,
`stringify_entries`) stand in for the accessors.

Complexity: every function is O(n) in the characters it examines, except
`split_at` and `inner_text`, which rebuild strings and are O(n²) on one
line. Config lines are short; this is not built for megabyte strings.

Sensitive config values: a mapping can hold API keys, tokens or passwords.
Do not log values from this module directly. `sensitive_keys(entries)` returns
the keys whose lowercased name contains `key`, `secret` or `token` so a caller
can warn about them; on the Python side, wrap those values with
`security.sandbox.SecretDrop` before logging or storing them.

## Public API

- `Entry` (struct)
- `parse_map` (fn)
- `parse_seq` (fn)
- `parse` (fn)
- `lookup` (fn)
- `has_key` (fn)
- `sensitive_keys` (fn)
- `parse_scalar` (fn)
- `stringify_scalar` (fn)
- `stringify_entries` (fn)
- `stringify_seq` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
