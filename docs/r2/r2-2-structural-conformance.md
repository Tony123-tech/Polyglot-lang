# R2-2: Structural conformance

Status: proposal. Cost: medium. Claims `E020` for an ambiguous or duplicated
conformance (it was `E020` when this proposal was written; SPEC 16's
placement check landed first and took that number).

## Motivation

`#[extend]` and plain `impl T { .. }` add inherent methods. A trait still has to
be named by an `impl Trait for T`, which means a type that already has the right
methods cannot satisfy a trait bound without a second declaration that repeats
the signatients. Go's interface satisfaction is structural, and that is the
ergonomic win: a type either has the method set or it does not.

## Surface

Nothing new is written. The change is in resolution:

```
trait Norm2 { fn norm2(self) -> i64; }
impl Vec2 { fn norm2(self) -> i64 = self.x * self.x + self.y * self.y; }

fn length<T: Norm2>(v: T) -> i64 { v.norm2() }   // Vec2 satisfies Norm2 without an impl line
```

A trait bound `T: Norm2` is satisfied when the method set visible on `T`
contains every method signature the trait declares. An explicit
`impl Norm2 for Vec2` still wins when present, so this is additive: nothing that
compiles today stops compiling.

## Semantics

- The method set is what the type resolves to, so an `#[extend]` method counts.
- Signature equality includes the receiver mode (`self`, `&self`, `&mut self`),
  parameter types and return type, matched nominally; no subtyping in the
  comparison.
- Generic methods must match with the trait's own parameter names replaced, not
  by name equality.
- An inherent method that shadows a trait method keeps winning at the call site,
  exactly as today. Conformance is about the bound, not about dispatch.

## Errors

- A type can satisfy two traits that declare the same method name with different
  signatures, and a bound names both: `E020`, message lists the two candidates.
- A bound is satisfied only through an inherent method that the caller cannot
  see (private `#[extend]`): `E020` with the visibility note, because silently
  accepting it would make the bound depend on file scope.
- Existing `E009`/`E016` are unchanged; conformance never rewrites a method body.

## Backend plan

Shared typing only. Lowering is untouched: an accepted program already calls the
methods it will call. The Python and native lanes therefore agree by
construction, and the c99/zig/wasm lanes see no new node.

## Acceptance tests

1. A type with a matching method set satisfies the bound on both lanes, and the
   generated code is identical to the explicit-`impl` version.
2. A missing method, or a receiver-mode difference, is rejected with a message
   naming the method and both signatures.
3. An explicit `impl` still wins when both exist (dispatch unchanged).
4. Two conflicting conformance candidates produce `E020` and the message names
   both traits.
5. The cross-consistency case set gains one case for `E020`, and the count in
   `docs/round1/README.md` stays honest (18 becomes 19).

## Risks

- **Verdict drift.** This is the only proposal that changes what already-compiling
  programs do, and only by accepting more. A bug here accepts a program that
  fails at run time, which is worse than refusing it. Mitigation: the method-set
  comparison is computed once per type and cached per compilation, and every
  acceptance test also asserts the negative.
- **Ambiguity creep.** Structural conformance invites a second trait with the
  same method name. `E020` must fire at the bound, not at the call, or the user
  sees a diagnostic far from the cause.
