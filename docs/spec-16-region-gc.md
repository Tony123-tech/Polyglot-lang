# SPEC 16 — Region-GC memory model (Experimental)

Status: the placement rules are enforced; the collector is not built.
`compiler/analysis/region_gc.py` decides who may point where and reports
`E018`, and the tree refuses to lower a `Gc<T>` program by name until there is a
collector to run it against. Everything that needs a heap — allocation, the
three-state header, guards, sweeping — is still a design, and this section is
written so the rules exist before the machinery they describe, with the negative
cases first because those decide whether the model holds together.

Error code: `E018`, added to `docs/error-codes.md` by the commit that made the
check emit it. The R2-2 and R2-3 proposals had named `E018` while they were
documents only; they now claim `E020`, because an implemented refusal outranks a
reserved one. `E019` stays free.

`docs/lifetime-and-borrow-check.md` describes the pass as it runs today; this
section is the extension that pass would need, and it says nothing about
enforcing the current one.

---

## 16.1 Scope

- **16.1.1** This section defines an experimental memory model that pairs the
  compile-time borrow checker with a runtime garbage collector. It is not part
  of the Tier 1 parity contract and no lane is required to implement it.
- **16.1.2** A program opts in by naming `Gc<T>`. A program that never names
  `Gc<T>` is unaffected: its memory model stays exactly SPEC 3 and
  `docs/lifetime-and-borrow-check.md`.
- **16.1.3** Opting in is per-type, not per-program. One file may hold both
  regions; a function that takes no `Gc<T>` keeps its current guarantees.

## 16.2 Regions

- **16.2.1** Memory is divided into two regions:
  - **Linear**: managed by the borrow checker. Freed by `drop` or by scope
    exit, as today. Never scanned by the collector.
  - **Collectable**: managed by the collector. Freed when it is unreachable
    *and* carries no live borrow.
- **16.2.2** The region of a value follows its type: `T`, `Box<T>`, `Vec<T>` and
  every type that does not mention `Gc` live in Linear; `Gc<T>` lives in
  Collectable.
- **16.2.3** A value's region never changes at run time. `Gc<T>` is always
  Collectable, a non-`Gc` value is always Linear, and no cast or coercion
  crosses the boundary.

## 16.3 Cross-region references

- **16.3.1** A Linear value may own a `Gc<T>`, and that ownership is the only
  cross-region edge the model needs. The collector treats a live owned
  `Gc<T>` as a root edge:
  - A local binding of type `Gc<T>` is a root for exactly the interval in which
    it is live — from its initialisation to the end of its scope, or to the
    `drop(gc_obj)` that ends it, whichever comes first.
  - An owned `Gc<T>` stored inside a Linear aggregate (`Box<Gc<T>>`,
    `Vec<Gc<T>>`, a struct field of type `Gc<T>`) is a root edge for exactly the
    interval in which the aggregate is live. When the aggregate drops or leaves
    its scope, that edge leaves the root set in the same step; the collector
    never keeps a root it was not told about.
  - Moving a `Gc<T>` out of one place and into another moves the edge, it does
    not duplicate it. There is one owner and therefore one edge.
- **16.3.2** A Collectable value must not hold a borrowed reference to a Linear
  value — `&T`, `&mut T`, or any type that transitively contains one. This is
  refused at compile time with `E018`.
- **16.3.3** A Collectable value must not hold a borrowed reference to another
  Collectable value as a field — `&Gc<T>`, `&mut Gc<T>`. It may hold an owned
  `Gc<T>` instead, including a cycle of owned `Gc<T>` fields. This is refused
  at compile time with `E018`.
- **16.3.4** A borrowed reference to a Collectable value may appear as a
  function argument, a return value, or a local binding, and may be reborrowed
  freely, provided it does not escape into anything Collectable holds: not a
  field, not an element, not a captured variable of a closure that is itself
  stored in the Collectable region. Escaping is a compile-time `E018`;
  a borrow that stays inside one function body or one call expression needs no
  declaration and no annotation.
- **16.3.5** The escape rule is the whole interface between the two regions:
  Linear may point at Collectable by ownership, Collectable may not point at
  Linear at all. Nothing else crosses.

## 16.4 Borrow guards

- **16.4.1** Every borrow of a Collectable value is tracked by a borrow guard.
  The guard is what makes "freed only when unreachable *and* unborrowed"
  checkable at run time.
- **16.4.2** If the borrow provably cannot outlive the object and cannot escape
  (§16.3.4), the guard is elided: no field is touched, no instruction is
  emitted. This is the common case — a method call that takes `&self`, a
  `borrow()` read inside one expression, an iterator over a `Gc<Vec<T>>` that
  does not outlive the loop.
- **16.4.3** Otherwise the object's header carries a borrow count, not a flag:
  - `borrow_count` is a `usize` incremented when a shared borrow is taken and
    decremented when that borrow ends.
  - Several shared borrows may be live at once; each owns one count.
  - A mutable borrow requires exclusivity: it may be taken only when
    `borrow_count` is `0`, it raises `borrow_count` to `1` for its own
    lifetime, and no other borrow may start while it is live.
  - The compiler inserts the increment on every control-flow path that starts
    the borrow and the decrement on every path that ends it, including
    early `return`, `break`/`continue` out of the region, `?` propagation, a
    `defer` block, and the unwinding path of a failed assertion. A single flag
    would be wrong here: the first shared borrow to end would clear it and a
    later shared borrow would be invisible to the collector.
- **16.4.4** Balance is a compiler obligation, not a run-time check. A missing
  decrement on any path is a compiler bug, and the implementation is expected
  to carry a structural pass that proves every guard has exactly one unguard per
  exit path before the program is accepted — the same shape as the balance
  argument `docs/lifetime-and-borrow-check.md` makes for `drop`.
- **16.4.5** A borrow guard never moves the object. The collector is
  non-moving (16.5.1), so a guard may hold a plain pointer for its lifetime and
  that pointer stays valid until the decrement.

## 16.5 The collector contract

- **16.5.1** The collector is non-moving mark-sweep in this version.
  Generational, copying and compacting collectors are Deferred (16.8.2).
- **16.5.2** An object with `borrow_count > 0` is never swept, whatever its
  reachability. Reachability decides whether a sweep *may* take the object;
  the count decides whether it *does*.
- **16.5.3** "The borrow ended" is a necessary but not sufficient condition for
  collection. An object whose last borrow ended may survive many cycles while
  a root still points at it, and that is correct behaviour, not a leak.
- **16.5.4** `drop(gc_obj)` makes the object unreachable immediately: the root
  edge goes away in that step, even if a borrow guard is still live. The object
  then enters the **pinned** state — unreachable, not free — and stays there
  until the last guard decrements `borrow_count` to `0`, at which point the next
  sweep frees it. The state table has exactly three rows:

  | State | Reachable | `borrow_count` | Swept |
  | ----- | --------- | -------------- | ----- |
  | live | yes | any | no |
  | pinned | no | `> 0` | no |
  | dead | no | `0` | yes |

- **16.5.5** Pinned is observable only to the collector. A guard that still
  points at a pinned object keeps working: the memory is intact, the pointer is
  stable (16.5.1, 16.4.5), and the object cannot be resurrected — user code has
  no path to it after `drop`, because the only `Gc<T>` handle was moved into
  `drop`. Pinned is therefore a delay, never a second life.
- **16.5.6** Aliasing between two borrows of the same Collectable object —
  shared plus mutable, or two mutable — is a borrow-check violation and reports
  `E009`, the same code the Linear region uses. `E018` is about *where a
  reference is stored*; `E009` stays about *how many are live*. Keeping the two
  codes apart is deliberate: the fix differs, so the diagnostic differs.
- **16.5.7** Cycles of owned `Gc<T>` fields are allowed and are ordinary garbage:
  they are unreachable together and are swept together. No cycle collector is
  needed for the model to be sound (16.8.4).

## 16.6 Negative cases (must be refused)

These are the cases the compiler has to reject, and each is a test the
implementation owes. The last column says where the case stands today:
`enforced` rows have a test in `tests/test_region_gc.py`, `awaited` rows are
named in `NOT_YET_ENFORCED` in `compiler/analysis/region_gc.py` so the document
and the check cannot drift apart, and the `E009` rows are the existing move and
borrow rules, which this section does not restate.

| # | Program shape | Refused at | Code | Today |
| - | ------------- | ---------- | ---- | ----- |
| N1 | `struct Node { next: &'a Node }` stored in `Gc<Node>` | struct field of a Collectable payload | `E018` | enforced |
| N2 | `Gc<&'a i64>` / `Gc<&'a T>` as any type | `Gc` type argument | `E018` | enforced |
| N3 | `let g = Gc::new(0); let r = &local; g.slot = r;` | assignment into a Collectable field | `E018` | enforced |
| N3b | `Gc::new(Node { field: &local })` | struct literal of a Collectable payload | `E018` | enforced |
| N4 | `g.next = &other_gc;` (shared borrow of another object as a field) | assignment into a Collectable field | `E018` | enforced |
| N5 | `fn peek(&self) -> &Gc<T>` result stored into another `Gc` object | the storing site, via the callee's signature | `E018` | awaited |
| N6 | a closure capturing `&'a Gc<T>` that is stored in a `Gc` field | capture list of a Collectable-stored closure | `E018` | awaited |
| N7 | `Gc<T>` where `T` itself carries a lifetime parameter | `Gc` type argument | `E018` | enforced |
| N8 | `let a = g.borrow(); let b = g.borrow_mut();` | borrow check | `E009` | existing rule |
| N9 | `drop(g); g.field` | move check | `E009` | existing rule |
| N10 | `let g = Gc::new(0); let r = &g; drop(g); use r;` | move/borrow check: the borrow pins the object past its owner | `E009` | existing rule |

The point of N10 is the one that looks harmless: dropping the owner while a
borrow is live is *not* `E018` and *not* a run-time resurrection, it is the
existing move rule applied to the handle, and the object survives as pinned only
because the borrow checker already forbade the program that would observe it.

## 16.7 Positive cases (must be accepted)

- **16.7.1** `Gc<T>` fields that own other `Gc<T>` — lists, trees, cycles.
- **16.7.2** A borrow passed to a function that does not store it, including a
  method's `&self` receiver.
- **16.7.3** A borrow held in a local binding for one function body, reborrowed,
  and dropped with the local.
- **16.7.4** A Linear struct owning a `Gc<T>`, including `Vec<Gc<T>>`.
- **16.7.5** A `Gc<T>` dropped while a method call on it is still running, in a
  program that cannot name the handle afterwards (the pinned window of
  16.5.4).
- **16.7.6** Programs that never name `Gc<T>` — unchanged in every respect.

## 16.8 Known limitations

- **16.8.1** No moving collector. A compacting collector would invalidate every
  live guard's pointer unless guards were handles, and that is a redesign.
- **16.8.2** Generational and copying collectors are Deferred, as is any
  promotion policy.
- **16.8.3** The borrow checker's last-use analysis is conservative, so an
  object may survive several cycles after its last use. Memory is not
  reclaimed early; it is reclaimed correctly.
- **16.8.4** No cycle collector. Unreachable cycles are garbage and are swept by
  reachability; there is no way to free *part* of a cycle.
- **16.8.5** Collectable values cannot hold borrowed references as fields at
  all. The design buys soundness by giving up that expressiveness rather than
  by paying for a write barrier.
- **16.8.6** The escape rule (§16.3.4) has to be interprocedural to elide
  guards. A first implementation may simply keep every guard, which is correct
  and slower; the elision is an optimisation that must be provable.
- **16.8.7** A type alias that hides a borrow (`type P = &'a i64`, then
  `Gc<P>`) is not resolved by the placement check today: the checker reads the
  tree, and the alias is a name that stands for a type it does not look up. The
  rule is written against the type (16.3.2), so this is a coverage gap in the
  check, named in `NOT_YET_ENFORCED` as `A1`, not a rule the model allows.
- **16.8.7** Finalisers are not part of this section. A `Gc<T>` whose `T` needs
  a destructor has no defined ordering with respect to other finalisers, and
  the design does not promise one.

## 16.9 What landing it would take

In order, because each step depends on the last:

1. `Gc<T>` parses as a type, and a program that never names it is unchanged
   (**landed**: the name is ordinary syntax and the lowering refusal is scoped
   to programs that mention it).
2. The `E018` placement check: field, element, capture and type-argument sites,
   with the negative cases above as tests, and the code table row in the same
   commit that makes the check emit (**landed** for N1–N4, N3b, N7; N5 and N6
   are named as awaited).
3. A non-moving mark-sweep heap with the three-state header, exercised on
   `Gc<Vec<T>>` and on a cycle.
4. Guards without elision first, then the escape analysis that removes them,
   with a balance pass proving one unguard per exit path.
5. A GC-stress mode that sweeps at every allocation, so a premature free
   fails a test instead of a demo.
