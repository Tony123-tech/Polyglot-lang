# Skipped items from the 300-item plan

Each entry names the item number, what was asked, and why it is not implemented.
An item is listed here only when the work would be an architectural change that
the surrounding code does not support; nothing here is a placeholder pretending
to work.

| Item | Request | Reason |
| ---- | ------- | ------ |
| 23 | Language-level async timer primitives (native only) | Async functions run to completion; there is no await scheduler to hang a timer on. The host layer has `runtime/concurrency/io.py` timers, but no language builtin reads them. |
| 41 | `#[verify]` formal verification | `compiler/formal` and `compiler/proof_ir` model proofs and witnesses, but no pass consumes a `#[verify]` attribute on a function, so attaching it would change nothing. |
| 43 | Integer overflow checks at compile time | Literal range errors are caught (E008), but constant folding of arithmetic does not exist, so `MAX + 1` is only detected at run time by the host language. |
| 44 | Const generics for array sizes | `const N: usize` parses, and `[T; N]` parses, but monomorphisation substitutes types only; substituting a const into an array length is not implemented. |
