# std:path

std:path — lexical path helpers that do not touch the filesystem.

Paths are normalized to `/` for inspection, so the same helpers work for
POSIX and Windows spellings. `normalize` is lexical: it never resolves `..`
against the filesystem, and it preserves a leading `/` (or a drive prefix
such as `C:` written as its first component).

## Public API

- `to_slash` (fn)
- `is_absolute` (fn)
- `join_path` (fn)
- `join_pair` (fn)
- `basename` (fn)
- `parent` (fn)
- `dirname` (fn)
- `extension` (fn)
- `stem` (fn)
- `with_extension` (fn)
- `normalize` (fn)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
