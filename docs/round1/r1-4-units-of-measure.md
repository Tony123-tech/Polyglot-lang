# R1-4 — units of measure

Status: landed. Declarations, suffixes, mixing and `as` between declared
scales all work: a cast folds the `scale(src)/scale(U)` factor at run time
(`250.0_cm as f64<m>` is `2.5`), while a value without a cast keeps the unit
it is written in (`250.0_cm` bound to `f64<cm>` prints `250.0`). A suffix on a
hex/binary/octal literal is E017, as the spec says. Code: E017.
SPEC target: 14.8.

## 1. Motivation

Adding a length to a duration, or a currency to a different currency, is the
class of bug that no amount of type discipline in the current language
catches: every one of them is `f64` or `i64`. F#'s units of measure put the
unit in the type and cost nothing at run time. Polyglot can adopt the same
idea cheaply because units are a *static* annotation that erases before code
generation — the backends never see them.

Scope for R1 is deliberately narrow: units on `i64` and `f64`, declared per
module, checked arithmetically, converted only by an explicit `as`.

## 2. Surface syntax

```polyglot
unit s;                        // base unit; dimension: time
unit ms = 0.001 s;             // 1 ms == 0.001 s
unit m;                        // base unit; dimension: length
unit km  = 1000.0 m;
unit h   = 3600.0 s;

fn speed(d: f64<m>, t: f64<s>) -> f64<m/s> {
    d / t
}

fn main() {
    let d: f64<km>   = 12.5_km;
    let t: f64<h>    = 2.0_h;
    let v            = speed(d as f64<m>, t as f64<s>);   // explicit conversion
    let bad          = d + t;                              // E017: m vs s
}
```

## 3. Grammar and lexer deltas

**Numeric suffix.** The lexer already stops a number at `_` unless the
following character is a digit (`_consume_digits`), so `10_000` stays one
`NUMBER` and `10_ms` currently lexes as `NUMBER("10")` + `IDENT("_ms")`. R1
changes exactly that case: right after a numeric literal, if the very next
two characters are `_` + an ASCII letter **with no whitespace between the
literal and the underscore**, the lexer consumes the identifier and emits
`TokenType.NUMBER` with the value and the suffix recorded separately (value
`"10"`, unit `"ms"`). Distinguishing rule, stated precisely:

- `10_000` → one `NUMBER` (underscore followed by a digit).
- `10_ms` → `NUMBER` with unit `ms`; no whitespace allowed between `10` and
  `_ms`.
- `10 _ms` → `NUMBER` + `IDENT("_ms")` (whitespace present, so not a suffix).

Hex, binary and octal literals do not take suffixes (E017 if written).

**Type syntax.** `f64<m>`, `i64<ms>`, `f64<m/s>`, `f64<km*h>`. In type position,
`<…>` after a numeric primitive is a unit argument, not a generic argument.
Unit argument grammar:

```
unit_arg  := unit_term { ("*" | "/") unit_term }
unit_term := IDENT | IDENT "::" IDENT
```

Left-associative, no parentheses, no exponent literals in R1. Because only
numeric primitives accept this form, `Foo<Bar>` is unaffected and no
ambiguity is introduced.

**Unit declarations.** A new statement in the module item list:

```
unit_decl := "unit" IDENT [ "=" NUMBER unit_arg ]
```

`unit s;` declares a base unit. `unit ms = 0.001 s;` declares a derived unit
with a scale relative to an existing unit. The right-hand expression is
restricted to `NUMBER unit_arg` (a literal, optionally with its own suffix,
followed by an existing unit); anything else is E017. Cycles among
declarations are E017 with the cycle path.

`unit` is a hard keyword only in module scope; as a local it stays refused by
the parser's existing "statement cannot start with X" path. Migration probe
required (README lexer budget).

## 4. Typing rules

**Representation.** A unit type is a primitive plus a dimension vector over
base units with rational exponents, plus a scale. Two unit types are
*compatible* when their dimension vectors are equal. `f64<km>` and `f64<m>`
are compatible; `f64<km>` and `f64<h>` are not.

**Literals.**
- A suffixed literal `12.5_km` has type `f64<km>` (or `i64<km>` when written
  without a fractional part and without an exponent — the existing literal
  classification rule decides which).
- A bare literal `2.0` is dimensionless. It coerces **only as a literal**, and
  only at the point where a unit type is expected from context (`let x: f64<m>
  = 3.0;`, an argument, a `return`). A *variable* of dimensionless type never
  coerces: `let z = 3.0; let d: f64<m> = z;` is E017. This keeps the coercion
  a compile-time constant fact rather than an implicit conversion channel.

**Operators.**

| operator | requirement | result |
|----------|-------------|--------|
| `+`, `-`, `%` | operands compatible | the common unit |
| `*` | none | dimension sum |
| `/` | none | dimension difference |
| unary `-` | none | same unit |
| `<`, `<=`, `>`, `>=`, `==`, `!=` | operands compatible | `bool` |
| `as f64<U>` | compatible with the source dimension | value scaled by `scale(src)/scale(U)` |
| `as f64<U>` with a different dimension | — | E017 |

`%` on units is defined but reads oddly; R1 keeps it legal for parity with
`+`/`-` and documents the reading ("same unit in, same unit out").

**Integer units.** `i64<ms>` is legal. `as` between two integer unit types
requires the scale ratio to be an integer at compile time; a fractional ratio
is E017 ("integer unit conversion 1 h → 1 s is not integral"). `as f64<U>`
from an integer unit is always allowed (widening to float).

**Unit mismatch reporting.** E017 carries both unit strings and the operator
location, plus the suggested fix: if a conversion exists in the module, the
help names it (`help: convert with \`as f64<s>\``).

## 5. Ownership and E009 interaction

None. Units are a property of the type, not of the value's lifetime; every
rule above is about arithmetic, and no unit-carrying type holds a borrow.
A unit type on a `Copy` primitive stays `Copy`; on an `i64`/`f64` it is always
`Copy`, so no move rules change.

## 6. Lowering

Units erase. Every backend receives `i64` or `f64` plus, the first time a
conversion appears, a compile-time folded scale factor:

- **Python:** `f64<m>` → `float`, `i64<ms>` → `int`; `x as f64<s>` → `x * 0.001`
  with the factor folded into the literal, or emitted as a named constant
  `_U_MS_PER_S = 0.001` when the factor is not exactly representable.
- **Rust:** same erasure; the cast becomes `x * 0.001_f64`. No newtype is
  emitted, so the Rust backend's diagnostic surface (`E004`) does not change.
- **c99 / zig / wasm / jit:** `double` / `long long`; cast is a multiply by a
  folded constant. Nothing else.
- Cross-backend float determinism: the scale factor is computed by the
  compiler in host `f64` and emitted as a decimal literal with the shortest
  round-tripping representation, so all backends evaluate the same bits.
  This must be stated as a Section 8 note because float formatting of a
  constant differs by backend if not pinned this way.

Because erasure happens in the front end, no backend needs a unit table and
the whole feature is testable with the existing parity harness.

## 7. Diagnostics

**E017 — unit mismatch.** Triggers: operator on incompatible units; `as`
between incompatible dimensions; fractional integer-unit conversion; unknown
unit name; duplicate unit declaration; cyclic unit definition; unit suffix on
a hex/binary/octal literal; unit on a non-`i64`/`f64` primitive.

Catalogs: `code.E017.title` ("unit mismatch"), `meaning`, `tip`,
`plain.E017` in all eight files. `docs/error-codes.md` and
`docs/diagnostic-spec.md` gain rows; the HTML generator
(`docs/error-codes.html`) is regenerated by the existing tool.

## 8. Acceptance tests

1. `test_r1_units_literal.py` — suffixed literals; `10_000` still groups
   digits; `10 _ms` is an identifier not a suffix.
2. `test_r1_units_add.py` — compatible `+`/`-`; `m + s` is E017 with both unit
   strings and a conversion hint.
3. `test_r1_units_muldiv.py` — `f64<m> / f64<s>` yields `f64<m/s>`; chained
   `*`/`/` associativity matches the left-associative unit grammar.
4. `test_r1_units_cast.py` — `d as f64<m>` scales by 1000 when `d: f64<km>`;
   `as` across dimensions is E017; integer unit cast with a fractional ratio
   is E017.
5. `test_r1_units_coercion.py` — literal coercion at an expected type; a
   dimensionless *variable* does not coerce.
6. `test_r1_units_decl.py` — base units, derived units, duplicate name,
   cycle, unknown unit.
7. `test_r1_units_erasure.py` — the generated Python and Rust sources contain
   no unit identifiers, and both backends produce bit-identical `f64`
   results for the cast cases.
8. `test_r1_units_bounds.py` — units on `usize`, `i32` (absent type) or a
   struct field of type `Vec<f64<m>>` behave per the rule (R1 allows units
   inside `Vec` element types; state which and test it).

## 9. Out of scope

- Units on `usize`/`isize`, on integers other than `i64`, and on compound
  types other than inside `Vec` element position.
- Rational exponents (`m^2`), unit literals with parentheses, and unit
  arithmetic with numeric exponents.
- Implicit conversion between compatible units anywhere except literal
  coercion at an expected type.
- Affine units (temperature with an offset); R1 scales only, never offsets.
- Currency as a unit with decimal rounding rules — the mechanism allows
  `unit hkd; unit usd = 0.128 usd_hkd hkd;`, but rounding policy is a
  separate batch.

## 10. Open questions

1. Should the unit namespace be per module or global? Proposal: per module,
   with `use` path-qualified re-export (`unit_arg` already allows `a::b`).
2. Should `as` be the only conversion channel, or should an explicit
   `convert(x, f64<s>)` builtin exist? Proposal: `as` only in R1, because the
   language already requires explicit casts at every numeric boundary
   (SPEC 2.4.6) and units should not be the exception.
3. Should a unit-carrying struct field print its unit in diagnostics? Proposal:
   yes; the type formatter must print `f64<m/s>` and this needs a
   `format_type` change plus a test.
4. Float folding: is host `f64` folding acceptable for `i64` unit scales above
   2^53? Proposal: for `i64`, the scale is folded in exact integer arithmetic
   when both scales are integers; otherwise the ratio must be integral by
   construction, so no precision loss is possible.

## 11. Slice plan

- **S1** lexer: numeric unit suffix + `unit` keyword; parser: `unit_decl`,
  unit type argument grammar. Grammar tests only.
- **S2** unit table + dimension algebra + declaration checks (duplicate,
  unknown, cycle).
- **S3** typing: literals, operators, `as`, literal coercion. E017 + catalogs
  + `explain`.
- **S4** erasure on python (no unit identifiers emitted) + tests.
- **S5** erasure on rust + parity + `E004` non-regression.
- **S6** c99/zig/wasm/jit erasure + folded constants + matrix rows.
- **S7** type formatter prints units; diagnostics snapshot tests updated.
- **S8** docs: SPEC 14.7, Section 8 note on folded float constants,
  cheatsheet, CHANGELOG, baseline refresh.
