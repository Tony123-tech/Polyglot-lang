# Skipped items from the 300-item plan

Each entry names the item number, what was asked, and why it is not implemented.
An item is listed here only when the work would be an architectural change that
the surrounding code does not support; nothing here is a placeholder pretending
to work.

| Item | Request | Reason |
| ---- | ------- | ------ |
| 61 | Higher-ranked trait bounds (`for<'a> Fn(&'a T)`) | The parser erases lifetimes (`for<...>` bounds are skipped at `parse_generics`), so a higher-ranked bound has no representation to check against; adding one means keeping lifetimes through inference, which is the whole lifetime layer. |
| 63 | Guards on `while let` | `WhileLet` carries a pattern and a value but no guard, and the three backends each lower it to a different loop shape; adding a guard means changing the node and all three lowerings. |
| 64 | `if let` chains (`if let A = x && let B = y`) | An `if let` chain is a conjunction of pattern tests; the AST has a single `IfLet`, and a chain would need a new node plus lowering in every backend. |
| 82 | `static_assert!` | There is no compile-time assertion form: macros are spliced by the token engine, and nothing evaluates a constant at declare time to compare. A runtime-check macro would be a different feature with a misleading name. |
| 83 | Union types (`union U { a: i64, b: f64 }`) | Storage overlap is needed; structs are plain dicts in Python and plain structs in C99, and neither backend has a field-aliasing representation. |
| 84 | `MaybeUninit<T>` | Requires uninitialised storage and a typed read-back; the Python backend always initialises (None) and C99 has no union-based storage to borrow. |
| 85 | Raw pointers (`*const T`, `*mut T`) | Pointers are a backend-level concept the language does not surface; adding them means an address-space story in all four backends, which the memory model (Python values, C99 structs, Zig, Rust) does not share. |
| 55 | Borrow splitting for disjoint fields | `&mut` bindings model map slots (`_MapSlot`), not struct fields; a field-level borrow region with per-field aliasing would need a proxy type in every backend, which is an architectural change rather than a pass. |
| 58 | LSP colour provider | The language has no colour literal or colour type, so there is nothing for `textDocument/documentColor` to report. |
| 23 | Language-level async timer primitives (native only) | Async functions run to completion; there is no await scheduler to hang a timer on. The host layer has `runtime/concurrency/io.py` timers, but no language builtin reads them. |
| 41 | `#[verify]` formal verification | `compiler/formal` and `compiler/proof_ir` model proofs and witnesses, but no pass consumes a `#[verify]` attribute on a function, so attaching it would change nothing. |
| 43 | Integer overflow checks at compile time | Literal range errors are caught (E008), but constant folding of arithmetic does not exist, so `MAX + 1` is only detected at run time by the host language. |
| 44 | Const generics for array sizes | `const N: usize` parses, and `[T; N]` parses, but monomorphisation substitutes types only; substituting a const into an array length is not implemented. |
