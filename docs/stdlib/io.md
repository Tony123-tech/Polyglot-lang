# std:io

std:io — byte buffers, chunked file readers/writers and boundary guards.

This module has no traits and no path type. It exposes text whole-file
helpers, a typed `Cursor` over a byte vector, and chunked `BufReader` /
`BufWriter` file types plus `copy`. All three types are real declarations;
there are no placeholder functions.

What this version deliberately does not do: no directory operations, no
rename or remove, no metadata or permission calls, and no append mode. A
writer creates or truncates on `new` and flushes on `close`.

Errors are returned as Result<T, String> with stable codes E001..E008:
E001 NotFound, E002 PermissionDenied, E003 InvalidInput,
E004 UnexpectedEof, E005 Interrupted, E006 AlreadyExists,
E007 WouldBlock, E008 Other.

The byte seam is chunked:
__fs_read_bytes(path, offset, count) -> Result<Vec<u8>, String>
__fs_write_bytes(path, offset, data) -> Result<(), String>
so `BufReader` and `BufWriter` stream in `buf_size` pieces instead of
loading a whole file into memory. `buf_size` must be at least 1; zero or a
negative value is `E003 InvalidInput`. A `read` size below zero reads to end
of file and zero reads nothing.

Sensitive files: `read_to_string` returns plain text. If a file contains a
password or token, do not log it; on the Python side wrap the value with
`security.sandbox.SecretDrop` before storing or printing it.

## Public API

- `read_to_string` (fn)
- `write_all` (fn)
- `copy` (fn)
- `Cursor` (struct)
- `cursor_new` (fn)
- `BufReader` (struct)
- `BufWriter` (struct)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
