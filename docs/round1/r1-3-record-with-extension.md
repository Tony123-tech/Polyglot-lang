# R1-3 — `with` update expression and extension methods

Status: landed. `with` updates a record; `#[extend]` registers its methods,
which lower to module-level functions and are called through the receiver, and
an untyped receiver resolves when exactly one extension owns the method name.
A chain result is an `Option`, so `o?.x with { .. }` is E016 rather than a
run-time `_Option has no field`; `o?.m()` still reaches an extension method.
Code: E016. SPEC target: 14.6, 13.7.

## 1. Motivation

Two gaps that every author hits within the first hour:

1. `let` is immutable by default, and building the "same value, one field
   different" is a full struct literal that re-states every field. Small
   values should read like a diff, not like a re-declaration.
2. A method that logically belongs to a type you do not own has no home. You
   either wrap the value in a newtype or write a free function and call it
   infix-style with an extra argument. Extension methods are the third
   option, and they must stay statically dispatched.

Neither feature touches the runtime, both are pure front-end plus call-site
rewriting.

## 2. Surface syntax

```polyglot
// with: a new value, listed fields replaced, everything else carried over
let moved = origin with { x: 10.0, y: 3.0 }
let renamed = user with { name: "ada" }

// chained
let p2 = p1 with { x: 1.0 } with { y: 2.0 }

// extension methods: any type, including primitives and stdlib types
#[extend]
impl String {
    fn shout(&self) -> String {
        self.to_upper() + "!"
    }
}

#[extend]
impl Vec<i64> {
    fn total(&self) -> i64 {
        self.iter().fold(0, |acc, v| acc + v)
    }
}

let loud = greeting.shout();
```

## 3. Grammar and lexer deltas

- `KEYWORDS["with"] = TokenType.WITH`. Migration probe required (README
  lexer budget). Fallback: contextual, active only after a complete
  expression and before `{` that opens a field list.
- No new operator.

```
update_expr := postfix_expr "with" "{" field_init {"," field_init} "}"
```

`field_init` is the existing struct-literal field syntax (`name: expr`), so
the field list reuses the struct-literal production rather than introducing a
second one. Trailing comma allowed as in struct literals. Empty list (`x with
{}`) is legal and means "the same value"; it must not be optimised away
silently in a way that changes move behaviour, so R1 defines it as a copy or
move of the base with no field change, reported identically on both backends.

**Placement rule (hard requirement).** `with` may appear as an initialiser, a
statement-level expression, a `return` operand, or a trailing block body's tail.
It MUST NOT appear unparenthesised in the header of `if` / `while` / `for` /
`match`, because `with { … }` and the header's own `{` would be ambiguous with
the existing block-after-header grammar. Parenthesising lifts the restriction
(`if (p with { x: 1 }).x > 0`).

**Extension declaration.** No new grammar: `#[extend]` is an ordinary
attribute in the existing attribute list the parser already collects for
`impl` blocks (`compiler/core/parser.py`, attributes are attached to
struct/union/enum/fn and to `impl`). The attribute is recognised by the
type checker; any other target (`#[extend] struct`) is E016.

## 4. Typing rules

**`with`.**

- The base expression MUST have a struct type (named struct, `#[repr(C)]`
  struct, or generic struct instance). An `enum`, a trait object, a `Vec`,
  or a primitive base is E016 ("`with` needs a struct; `Vec<i64>` is not one").
- Every listed field MUST exist on the base type, MUST appear at most once,
  and its value MUST type-check against the declared field type. A missing
  field is E016 listing the available fields.
- Field order in the literal does not matter; the result's field order is the
  declaration's.
- The result type is exactly the base type. Field paths (`a.b: 1`) are not
  accepted in R1.
- **Move semantics.** The base expression is *moved* into the update, and the
  untouched fields are moved out of it. If the whole struct type is `Copy`,
  the base is semantically copied instead. Consequence: after
  `let q = p with { x: 1.0 };`, using `p` is E009 only when the struct is not
  `Copy`. This keeps one rule instead of two and it composes with the
  existing move checker with no new state.
- Base may be any place expression or temporary. When the base is a
  temporary, the update is a pure value operation.

**Extension methods.**

- `#[extend] impl T { fn m(…) -> R { … } }` declares methods on the type
  named by `T`. `T` may be a primitive, a stdlib type, a `Vec<E>`, or a
  user type; the attribute is what grants the right to name a type the
  module does not own.
- An extension method's first parameter MUST be `self`, `&self` or
  `&mut self`, as any method. A method without a receiver is E016.
- An extension method MUST NOT be named the same as an inherent method of
  `T` declared anywhere in the same crate (E016: "`T::m` already exists
  inherently; rename the extension"). Inherent methods always win; this
  removes resolution ambiguity entirely rather than defining precedence.
- Two extension methods with the same name on the same `T`, both in scope,
  are E016 and both declaration sites are reported. Two extensions with the
  same name but on different `T` are fine.
- Generic extension methods are allowed (`#[extend] impl Vec<T> { fn first_or(&self, d: T) -> T }`) under the existing bound rules for `impl<T>`.
- Extension bodies are checked exactly like inherent methods, including
  `&mut self` borrow rules and E009.
- Trait-method dispatch is untouched: an extension never participates in
  trait resolution, so `impl Trait for T` and `#[extend] impl T` cannot
  interleave ambiguously.

## 5. Ownership and E009 interaction

- `with` moves (or copies) exactly one value and constructs one new value; no
  aliasing is introduced, so no borrow is held across the update expression.
- `x.shout()` on an extension taking `&self` is the same shared borrow as any
  method: the borrow lasts for the call, not for the statement.
- An extension taking `&mut self` participates in the existing "one mutable
  borrow" rule, with no special case.
- `#[extend]` on a type with interior mutability or a raw pointer follows the
  existing `unsafe` rules; the attribute grants naming rights, not extra
  capabilities.

## 6. Lowering

**`with`.**

- Python: build a new instance of the struct class, copying the base's
  attribute dict and overwriting the listed keys, in declaration field order.
  Because Python's objects are references, the "move" is only visible to the
  checker; the runtime keeps the old object alive until it is collected. This
  is a checker-only difference, not an observable platform difference, so it
  does not need a Section 8 entry — but it MUST be stated in the doc.
- Rust: emit the native struct update literal `T { x: 1.0, ..p }`. `rustc`'s
  own rule (base must be complete, moved or copied) is exactly the rule
  above, so this is a direct mapping with no emulation.
- c99 / zig / wasm / jit: a field-by-field struct construction with the
  untouched fields memcpy'd from the base. Landed in the follow-up slice;
  until then `with` on a non-`Copy` struct is refused by name with E003.

**Extension methods.**

- The call-site rewrite is the whole lowering: `x.shout()` becomes
  `__ext_String_shout(x)`, a free function emitted in the same module as the
  extension block, with a stable mangled name
  `__ext_<TypeName>_<method>`. This works identically on every backend,
  needs no trait machinery, and keeps dispatch fully static.
- Python: emits `def __ext_String_shout(x): ...` next to the module's other
  functions and rewrites the call.
- Rust: emits the same free function; no synthetic trait is required. (A
  synthetic trait would be needed only if the language wanted trait-object
  extension dispatch, which R1 does not.)
- c99/zig/wasm/jit: the same free-function lowering, with the existing
  per-backend parameter-passing rules (`&self` → pointer, by value → copy).
  Extension methods on primitives are the interesting c99 case
  (`__ext_i64_abs(x)`), and they need no boxing because the rewrite passes by
  value.

## 7. Diagnostics

**E016 — update/extension misuse.** Triggers: `with` on a non-struct;
  unknown field; duplicate field; field type mismatch (this one reuses the
  ordinary type-mismatch code E001 with the field path in the message —
  decided so that authors do not see a new code for an old mistake);
  `#[extend]` on a non-`impl`; extension method without a receiver;
  extension name colliding with an inherent method; two same-name extensions
  on one type.

Catalogs: `code.E016.title` ("record update / extension conflict"),
`meaning`, `tip`, `plain.E016` in all eight files.

## 8. Acceptance tests

1. `test_r1_with_basic.py` — one field replaced, others carried; result is a
   distinct value; chained `with`.
2. `test_r1_with_unknown_field.py` — E016 with the available-fields list.
3. `test_r1_with_duplicate_field.py` — E016.
4. `test_r1_with_enum_rejected.py` — `with` on an enum variant value is E016.
5. `test_r1_with_move.py` — non-`Copy` struct: base is moved, later use is
   E009; `Copy` struct: base is still usable and the values are equal.
6. `test_r1_with_empty.py` — `x with {}` keeps field order and move
   behaviour.
7. `test_r1_with_header_rejected.py` — unparenthesised `with` in an `if`
   header is a parse error with a pointed message; parenthesised works.
8. `test_r1_extend_basic.py` — extension on `String`, on `Vec<i64>`, on a
   user struct; call syntax resolves.
9. `test_r1_extend_collision.py` — extension colliding with an inherent
   method is E016, naming both sites; two extensions on different types with
   the same name are fine.
10. `test_r1_extend_receiver.py` — extension without a receiver is E016;
    `&mut self` extension obeys E009.
11. Parity: python vs rust for cases 1, 5, 8.

## 9. Out of scope

- Nested field paths (`with { a.b: 1 }`).
- `with` on enums, tuples, or trait objects.
- Extension traits (`#[extend] trait`), extension on a type parameter inside a
  generic function body without a concrete type at the call site.
- Operator overloading (the C++ batch owns that), and `#[extend]` used as a
  general escape hatch for orphan rules on `impl Trait`.

## 10. Open questions

1. Is `with` a keyword or contextual? Probe decides; the lowering is
   identical either way.
2. Should `with` be allowed to *borrow* the base for `Copy` structs so that a
   larger `Copy` struct avoids a copy? Proposal: no in R1; the current rule
   ("Copy ⇒ copy, else ⇒ move") is one sentence and matches Rust exactly.
3. Should extension methods be visible across modules only via `use`, or
   globally? Proposal: they follow the existing visibility rules — a
   `#[extend]` block is `pub`-annotatable and its methods obey `use`, so a
   non-exported extension does not leak a new global method surface.
4. Python: does the extension free function need to be registered in the
   method table so that dynamic-looking dispatch still works? Proposal: no —
   all call sites are rewritten statically; the method table is only for the
   language's built-in surface.

## 11. Slice plan

- **S1** lexer `with` + parser `update_expr` + placement rule. Grammar tests.
- **S2** typing: `with` on structs, field checks, move/copy rule. E016 +
  catalogs + `explain`.
- **S3** python lowering for `with`.
- **S4** rust lowering for `with` (`T { .., ..base }`) + parity.
- **S5** attribute recognition `#[extend]` + receiver/collision checks.
- **S6** call-site rewrite to `__ext_*` on python and rust + parity.
- **S7** c99/zig/wasm/jit `with` and extension lowering, or explicit E003
  refusals with matrix rows.
- **S8** docs: SPEC 14.6, cheatsheet, diagnostic-spec, CHANGELOG,
  baseline refresh.
