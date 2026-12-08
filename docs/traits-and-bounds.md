# Traits and bounds: what an impl owes, and what a call must prove

`backends/trait_conformance.py` runs in the shared pre-pass
(`backends/move_check.py`), before either backend lowers a program, so a
program that violates a trait rule is refused identically on the Python and the
native lane, with the same `E001` and the same line.

Three rules live there, and they are the only trait rules that are decidable
from the syntax alone.

## 1. The impl must match the trait's associated types

For every `impl Trait for Type` whose `Trait` is declared in the same program:

| Shape | Headline |
| --- | --- |
| `type Wrong = ...;` where the trait declares `Item` | `` `Wrong` is not an associated type of `Container` `` |
| `type Item<'a, 'b> = ...;` where the trait declares one lifetime | `` associated type `Item` takes 1 lifetime, but the impl gives 2 `` |
| the trait declares `type Item;` with no default and the impl omits it | `` the impl of `Container` is missing `type Item` `` |

Only the declaration's lifetime arity is compared, not the shape of the
definition. `type Item<'a> = &'a i64;` and `type Item<'a> = i64;` both pass:
whether the body honours the promise is a borrow-checking question, not a
conformance one.

## 2. A higher-ranked bound must use its binders

`for<'a> Fn(&'a i64) -> i64` promises an argument for every caller lifetime.
A binder the bound never mentions does nothing, and is refused:

```
error[E001]: the higher-ranked binder `'a` is never used
```

Binding the same lifetime twice (`for<'a, 'a>`) is refused first, because it is
the reason the bound could not mean what it says.

## 3. A call must satisfy the bound, when the argument's type is written down

`fn talk<T: Speak>(t: T)` with `let r = Rock { }; talk(r)` is refused:

```
error[E001]: the trait bound `Rock: Speak` is not satisfied
  reason: `talk` requires `T: Speak`, and `Rock` has no `impl Speak for Rock` in this program
```

The check reads a type from exactly two places: a struct literal, and a `let`
in the same function body whose value or annotation names a bare type. An
argument that is a call result, a field, a parameter or a method result is left
alone — a check that guesses is worse than no check, because its false
positives are indistinguishable from real errors.

For `T: for<'a> Fn(&'a X) -> Y` the argument is a closure, and its declared
parameter types must match the bound's:

```
error[E001]: the closure parameter `v` does not match `for<'a> Fn(&'a i64) -> i64`
  reason: `apply` needs `F: for<'a> Fn(&'a i64) -> i64`, so the closure receives `&'a i64`, not `i64`
  help: declare the parameter as `&i64`
```

A closure with an unannotated parameter is not checked: its type is inferred by
the backend, and this pass does not infer.

## `Send`: a closure handed to a thread may not carry a `!Send` handle

`Rc`, `Cell` and `RefCell` are single-threaded by construction, so a closure
passed to `thread::spawn` that captures one is refused:

```
error[E001]: `Rc<_>` cannot be sent between threads safely
  reason: the closure passed to `thread::spawn` captures `a`, whose type is `Rc`, and `Rc` is not `Send`
  help: use `Arc` for shared ownership across threads, or keep the value on one thread
```

The captured type is read from the binding's initialiser (`Rc::new(...)`,
`Cell::new(...)`, `RefCell::new(...)`) or from a bare annotation. The Python
lane copies captured values and so cannot notice this at run time; the rule has
to be static, and it is a property of the trait, so it lives in the same pass.

## GAT use sites

`Self::Item<'a>` parses because a lifetime may occupy a type-argument slot
(`compiler/core/parser.py`, `parse_type_name`), and a parameter may write
`&'a self` (`parse_pattern_atom`). The lifetime is kept as a `TypeName` whose
name is the lifetime, which is enough for the arity check and needs no new node
that every pass would have to learn.

## What this does not do

- No lifetime inference. Regions are not solved here; see
  `docs/lifetime-and-borrow-check.md` for the rules the borrow pass does keep.
- No trait-object dispatch. `dyn Trait` is lowered by the backends; this pass
  only checks that the impl exists when a call names a concrete type.
- No bound inference through generics. `fn f<T: Speak>(t: T) { g(t) }` where
  `g<U: Speak>` is not traced: the argument's type is a type parameter, and the
  bound is already carried by `T`, so there is nothing to prove.
