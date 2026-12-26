# std:fs

std:fs — practical file helpers returning Result

Thin wrappers over the host seam. All error messages produced by the host
are passed through unchanged; the combinators add only their own documented
behaviour. No path normalization is performed here.

## Public API

- `read_text` (fn)
- `write_text` (fn)
- `append_text` (fn)
- `exists` (fn)
- `remove` (fn)
- `read_text_or` (fn)
- `write_text_if_missing` (fn)
- `read_text_nonempty` (fn)
- `read_lines` (fn)
- `create_dir` (fn)
- `metadata_size` (fn)
- `is_file` (fn)
- `is_dir` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
