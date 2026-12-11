# The borrow check, and what it refuses

`check_moves` runs one ownership pass before either backend lowers a program
(`backends/borrow_checker.py`, then `backends/move_check.py`). Because the pass
is shared, the Python lane and the native lane refuse the same program with the
same `E009`, at the same line and column.

## What the pass tracks

A binding is alive, moved, dropped, or a borrow of a place. A borrow is live
while the binding that holds it is still used: the pass computes each holder's
last use line, so a borrow ends where its holder does.

Places are dotted paths (`p`, `p.left`, `v.items[0]` keeps the receiver). Two
places overlap when they are equal or one is the other's ancestor. Overlap is
what decides a conflict, so `&p.left` and `&mut p.right` coexist while
`&mut p` and `&p.left` do not.

## What it refuses

| Shape | Headline |
| --- | --- |
| Second `&mut` of a place with a live borrow | `cannot borrow `v` twice` |
| Any use, move, drop or assignment of a place under a live `&mut` | `cannot use `v` while it is mutably borrowed` |
| `&local` returned from a function | `cannot return a reference to a local` |
| A parameter returned under a lifetime the return type does not promise | `lifetime mismatch in the return type` |
| An elided return lifetime with two input lifetimes | `cannot infer the lifetime of the returned reference` |
| Move then use, double drop, assignment while borrowed | `use of moved value`, `cannot drop twice`, `cannot assign while borrowed` |

Two shared borrows of one place are legal. A single mutable borrow alongside
disjoint fields is legal. Returning the parameter whose lifetime matches the
promise is legal, and so is the single-input elision case
(`fn f(x: &i64) -> &i64 { x }`).

## Borrows that come from control flow

`for x in &v` does not name a binding, so the pass used to miss the borrow
entirely and `for x in &v { v.push(1); }` was accepted. It is rustc's E0502:
the loop borrows `v` for its whole body. The pass now opens a synthetic holder
(`__for_borrow_<line>`) that lives from the loop header to the end of the body
and closes with it, so the NLL cases stay legal — reading `v` inside the loop
and mutating it after the loop are both accepted, and a nested `for x in &v`
inside another is fine.

A method call needs `&mut self`, so it conflicts with a live shared borrow
whatever created it. The list is explicit rather than derived:
`push`, `pop`, `insert`, `remove`, `clear`, `sort`, `sort_by`, `extend`,
`truncate`, `retain`, `dedup`, `resize`, `append`, `reverse`, `swap`, `fill`,
`drain`. A method outside the list is treated as a read, which is the same
conservative direction the rest of the pass takes.

## Drop happens at the scope exit

A block's own bindings drop at its exit, innermost last and in reverse
declaration order; a `break` or `continue` drops the locals of every scope it
leaves before the jump, and the same holds for `return`. `mem::forget(x)` is a
move: the destructor never runs, and a later use of `x` is `E009`, not a
silent second drop.

## What it does not decide

Regions are not inferred: an elided signature is accepted only when the rule
leaves one answer, and a named lifetime must match exactly. Interior mutability
(`RefCell`) is not modelled here; it is a run-time rule, checked in the cell.
When the guard refuses (`already borrowed` / `already mutably borrowed`), the
CLI reports it as the same `E009` five-line shape rather than a bare
`RuntimeError`, so the cell and the pass speak one language. `Pin` carries its
own place rule. Neither is part of this pass.

`compiler/types/lifetimes.py` holds richer region helpers (outlives solving,
generativity, erasure) behind the framework registry. They are not the gate;
`check_moves` is, and this document describes what the gate actually decides.

## See also

`docs/spec-16-region-gc.md` is the experimental extension: a second region whose
objects are freed by a collector instead of by scope exit, with `E019` refusing
the place where a borrow would outlive the region it came from. It is a design
document, not a rule this pass enforces, and it does not change anything above.
