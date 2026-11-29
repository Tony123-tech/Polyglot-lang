# C99 boundary round 2 — batch plan (S1–S6 and P1–P3 landed locally, audit pending)

Goal: extend what a C99 function may accept and return across its boundary,
building on the `&Vec<T>` borrow and owned `Vec<T>` return landed in
SPEC 10.118. Each slice is independently verifiable; one commit per slice;
the batch pushes only after every gate is green.

## Slices

### S1 — `&mut Vec<T>` mutable borrow parameter — landed (SPEC 10.119)
- Param lowers to `pg_vec_<elem> *v` (no `const`); the caller passes `&xs`.
- Permit `push` and element assignment through a mutable borrowed receiver.
- Refuse by name: temporary argument to a borrowed parameter; by-value `Vec`
  parameter stays refused.
- Verify: standalone compile + run; ASan leak/use-after-free clean.

### S2 — struct by-value parameter — landed (SPEC 10.121)
- Scalar-field structs may cross the boundary as a value parameter.
- Callee drops heap members recursively at every exit (tail / `return`).
- Structs holding a `Vec`/`String` payload still refused by name in this slice.

### S3 — struct by-value return — landed (SPEC 10.122)
- `-> Point` returns the struct by value; the caller owns the result and drops
  it at scope exit. The source local is moved out, not copied and freed twice.
- Same shallow-copy ownership rule as the owned `Vec` return (10.118).

### S4 — multi-field enum payload variants — landed (SPEC 10.123)
- Tagged-union variants currently carry one scalar payload; extend to several
  scalar fields in the generated tagged struct + union, with recursive drop.

### S5 — Vec method parity — landed (SPEC 10.124, extended by 10.125–10.127)
- Compare the Vec method surface exposed by the Python/native backends; land
  the ones safe for the C99 slice (e.g. `pop`, `contains`, `get`) in codegen
  plus tests. Anything unsupported stays refused by name.

### S6 — docs, baseline, gates — landed (baseline 3355)
- SPEC clauses from 10.119 onward; CHANGELOG / README / NOTES updates;
  baseline numbers aligned in README, SPEC §12.1, NOTES.
- Gates: `pytest -q`, `ruff check`, `ruff format --check`, `lint_docs`,
  `check_docs_sync`; slow lane left as recorded.

### P1 — `Vec::pop` / `first` / `last` — landed (SPEC 10.125)
- Each returns `Option<elem>`; `pop` consumes the tail through a mutable
  receiver, `first`/`last` read a const receiver, empty yields `None`.
- `pop` on a borrowed `Vec` is refused by name; extra arguments are refused.

### P2 — wildcard payload patterns — landed (SPEC 10.126)
- `Some(_)`, `Ok(_)`, `Err(_)` and `Variant(_, b)` match without binding.

### P3 — `Vec::get(i)` — landed (SPEC 10.127)
- Returns `Option<elem>` with a two-sided bounds test, so the read never leaves
  the buffer; shared `Option` struct with the other three helpers.

## Non-goals this batch
- Vec values, structs and closures crossing the ctypes FFI wrapper; native
  verification stays on standalone executables.
- `Vec<struct>` element instantiation.
- New shared error codes; unsupported constructs keep name-based
  `C99UnsupportedError` messages.
- M3j full completion (multi-field payloads only; deeper patterns remain).

## Ownership rules carried over
- Borrowed receivers are read-only unless the parameter is `&mut`.
- Owned returns move the buffer/struct out of the source frame.
- Every heap-owning local or parameter is released at every scope exit,
  including early `return`; moved slots are skipped.
