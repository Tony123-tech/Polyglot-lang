# Rust ergonomics: plans instead of boilerplate

Three problems Rust programmers keep hitting are modelled in
`backends/rust/` as **plans**: deterministic descriptions of what Rust code
would look like and what rustc would reject. They generate no Rust source and
invoke no Cargo, so they are importable and testable anywhere the toolchain
itself is installed.

Why plans and not generated code: the point of each of these is a *decision*
(does my impl set cohere, are my dispatch arms disjoint, is this cleanup order
correct), and a decision is easier to assert than a 90-line `unsafe` block.
Nothing here claims a performance property. The limits are in SPEC 10.56 and
the requirements are in SPEC 8.22.

## Trait plans (`backends.rust.traits_ext`)

### Coherent extension

Implementing a trait for a type you do not own is legal exactly when your crate
owns the trait or the type. The plan says which, and refuses the rest before
anyone writes the impl:

```python
from backends.rust.traits_ext import rste_impl_plan

rste_impl_plan(
    [
        {"trait": "Show", "trait_local": True, "for_type": "f64", "type_local": False},
    ]
)["emitted"]
# ('impl Show for f64',)
```

Two foreign items raise `E002` with the orphan-rule explanation, and a
duplicate concrete impl raises `E002` naming both positions.

### Blanket composition

An adapter chain is a set of `requires`/`provides` edges. `rste_compose` walks
them in declaration order and returns the path plus the single `where` clause a
caller would otherwise hand-write:

```python
from backends.rust.traits_ext import rste_compose

plan = rste_compose(
    [
        {"name": "num", "requires": [], "provides": ["Num"]},
        {"name": "fmt", "requires": ["Num"], "provides": ["Fmt"]},
        {"name": "print", "requires": ["Fmt"], "provides": ["Printable"]},
    ],
    target="Printable",
)
plan["path"]  # ('num', 'fmt', 'print')
```

A cycle raises `E005`; an unreachable target raises `E002` naming the bounds
that are missing.

### Fast-path dispatch, honestly flagged

Disjointness is checked against the `covers` list each arm declares — the plan
trusts coverage arguments instead of guessing them, which is the only way a
dispatch stays correct as arms are added:

```python
from backends.rust.traits_ext import rste_fast_path

plan = rste_fast_path(
    [
        {"category": "primitive", "handler": "add_i64", "covers": ["i64"]},
        {"category": "concrete", "handler": "add_widget", "covers": ["Widget"]},
    ],
    fallback="add_generic",
)
plan["arms"]  # ('i64 => add_i64', 'Widget => add_widget', '_ => add_generic')
plan["requires_specialization"]  # False
```

A generic `Copy` arm (`covers=["T"]`) sets `requires_specialization=True` and
`stable=False`, because that arm can only exist on nightly `specialization`. The
plan never reports such a dispatch as stable. Two arms covering a shared type
raise `E002` naming that type.

### Iterator and `Try` shapes

`rste_iter_adapter` and `rste_try_adapter` emit the associated-type shape,
including the lifetime binder a borrowed adapter needs and the residual type a
`Try` adapter carries:

```python
rste_iter_adapter("i64", borrowed=True, fallible=True, error_type="PillarError")["item"]
# "Result<&'a i64, PillarError>"
```

## Borrow splitting (`backends.rust.borrow_ergo`)

### Two mutable fields, one struct

```python
from backends.rust.borrow_ergo import rsbe_split_fields

rsbe_split_fields(["left", "right"])["emitted"]
# ('let left = &mut self.left;', 'let right = &mut self.right;')
```

A split while a whole-struct borrow is live raises `E002` — that is the case
where the alternative is cloning the whole value or reaching for
`Rc<RefCell<..>>`.

### Disjoint slice windows

`rsbe_split_windows` validates half-open ranges and returns the covered count
and the gaps, which is the argument a reviewer wants:

```python
plan = rsbe_split_windows(10, [(0, 3), (3, 7)])
plan["covered"]  # 7
plan["gaps"]  # ((7, 10),)
```

Overlap raises `E002` naming both ranges; out-of-bounds raises `E001`.

### Generational arenas

`rsbe_arena_plan` describes `ArenaKey { index, epoch }` and the slot header;
`rsbe_arena_simulate` actually runs the protocol, so the stale-handle property
is testable rather than asserted:

```python
from backends.rust.borrow_ergo import rsbe_arena_simulate

result = rsbe_arena_simulate(
    [
        {"op": "insert", "value": "old"},
        {"op": "remove", "key": {"index": 0, "epoch": 0}},
        {"op": "insert", "value": "new"},
        {"op": "get", "key": {"index": 0, "epoch": 0}},
    ]
)
[entry["outcome"] for entry in result["trace"]]  # ['ok', 'ok', 'ok', 'stale']
```

The slot is alive again when the last `get` runs, and the old key still
resolves to nothing. A slot whose generation reaches the configured limit is
reported `burned` instead of wrapping.

### Scoped cleanup

`rsbe_scope_exit` plans a guard whose `Drop` runs the actions in reverse
acquisition order, so an early return and an unwind get the same cleanup:

```python
rsbe_scope_exit(["open_file", "begin_tx"])["drop_order"]  # ('begin_tx', 'open_file')
```

## Async and PyO3 boundaries (`backends.rust.async_interop`)

### Error context that is kept

`map_err` chains throw away the layer that explains the failure.
`rsai_error_chain` keeps every layer and maps each one onto the `E001`-`E008`
surface:

```text
error[E002]: report is empty
  in: write_report
  caused by [E006] read_text: missing input
```

`rsai_aggregate` is the non-short-circuiting counterpart: it dedupes, sorts
deterministically, reports every failure, and picks the lowest code as the
headline so a caller that prints only one code still sees the most structural
problem.

### Cancellation-safe schedules

- `rsai_retry_plan` returns `attempts - 1` waits, the capped exponential
  schedule, and the checkpoints where a cancellation is observed. It states
  plainly that a cancellation during an attempt is safe only when that attempt
  is idempotent.
- `rsai_deadline_plan` allocates a budget so the sum is exactly the budget,
  gives every step its minimum, and raises `E002` when the minimums exceed the
  budget instead of silently shaving a step.
- `rsai_cancel_scope` refuses a step with no commit point (`E002`), lists
  commit order and reverse rollback order, and names the safe cancellation
  windows.

### GIL discipline and typed conversions

`rsai_gil_plan` refuses a Python-object operation inside an `allow_threads`
region (`E002`), which is the boundary PEP 667 makes observable — a dict view
mutated while the GIL is released is a race, not a convenience. The conversion
helpers are closed tables on purpose: `rsai_convert_result` lists the `Result`
pairs this boundary knows, and `rsai_convert_enum` refuses a variant carrying a
reference because a `&T` payload cannot outlive the call.

## The GIL and RAII ownership module

`backends/rust/gil.py` keeps the existing twenty public entry points and adds
twenty extension helpers below them. The extensions are exported by name rather
than added to `__all__`, because the rollout inventory pins that list at twenty
names. Each helper validates its inputs with the same `_fail`, `_identifier`,
`_balanced`, `_type_text` and `_names` helpers as the original functions.

### GIL state and transitions

- `rsg_gil_state_detach_attach` accepts `detach` and `attach` as aliases for
  `allow_threads` and `with_gil`, and reports how many of each it saw.
- `rsg_gil_transition_graph` returns the two legal edges between `held` and
  `released`; it is static data for documentation and tests.
- `rsg_gil_nesting_check` rejects a nested `allow_threads` or a `with_gil`
  inside an `allow_threads` closure with `E007`.

### Borrows, owned handles and refcounts

- `rsg_borrow_snapshot_batch` clones a list of `Bound` references into `Py`
  handles in one deterministic mapping.
- `rsg_owned_handle_batch` requires a declared `Py<T>` type per name and emits
  one `clone_ref(py)` binding per handle.
- `rsg_borrow_to_owned` generalises the snapshot to `&T`, `&mut T` and
  `Bound<'py, T>`.
- `rsg_ref_count_audit` reports every lexical `clone_ref` and `drop`, with the
  net delta. It is an audit of the emitted text, not a runtime count.

### RAII and drop order

- `rsg_raii_guard_from_map` builds guards from a name-to-metadata map and
  releases them in reverse lexical order.
- `rsg_drop_order_multi` models nested scopes: inner scope first, reverse
  declaration order within each scope.
- `rsg_resource_cleanup_plan` emits a cleanup order and an
  `impl Drop for __PolyglotCleanup` skeleton. The skeleton is deliberately not
  compiled by this module.

### Async Send/Sync

- `rsg_async_send_check_extended` rejects `Rc`, `Cell`, `RefCell`, raw
  pointers and caller-supplied type names in addition to the base checks.
- `rsg_async_lifetime_check` rejects explicitly named non-`'static`
  reference lifetimes in an async body.
- `rsg_async_capture_plan` emits a sorted capture plan for `value`, `clone`
  and `ref` modes, marking references as non-`Send`.

### Contention and cost models

- `rsg_gil_contention_simulate` adds work per thread and computes handoffs,
  throughput and fairness from fixed arithmetic.
- `rsg_gil_release_cost_model` prices `allow_threads`, `detach`, `clone_ref`
  and `clone` calls in relative ticks.
- `rsg_gil_hold_time_estimate` counts Python API calls outside a released
  region and assigns fixed ticks.

### Plan validation and reporting

- `rsg_gil_plan_validate` checks snapshot drops, unique names, the result type
  and a non-strict ownership audit.
- `rsg_gil_plan_compile_check` appends the drops and runs a balanced-delimiter
  and `py.` marker check. `cargo_available` is reported, but no Cargo project
  is created, so the method remains regex-based.
- `rsg_gil_audit_report` adds line numbers and suggested fixes to the
  ownership audit.
- `rsg_gil_docs_example` returns a deterministic, docstring-ready function
  built from `rsg_gil_plan`.

## Type-system foundations (`compiler.types.foundations`)

The checker has one deterministic home for the three constructs that used to
fall through to "unsupported": higher-ranked bounds, generic associated types,
and field-level borrow splitting. The module is pure Python and makes no
allocation or runtime claim.

```python
from compiler.types.foundations import (
    found_hrtb_validate,
    found_gat_signature,
    found_borrow_split,
)

# for<'a> Fn(&'a i64) -> i64
hrtb = found_hrtb_validate(parsed_binder)
hrtb["canonical"]  # "for<'a> Fn(&'a i64) -> i64"

# type Item<'a, T> = &'a T
gat = found_gat_signature("Item", ["'a", "T"], "&'a T")

# Two sibling fields can be mutably borrowed together.
split = found_borrow_split(["borrow s.a mut", "borrow s.b mut"])
split["split_paths"]  # ("s.a", "s.b")
```

The parser keeps a lifetime binder only where it has meaning: on `for<...>`
bounds and on a GAT declaration. Ordinary function lifetime parameters are
still erased, so existing programs and `infer_function_signature` keep their
old shape. `check_foundations` runs from both `polyglot check` entry paths and
reports an unused binder or duplicate GAT parameter before lowering.

The borrow side is wired into `backends/borrow_checker.py`: a place path such
as `s.a.b` is tracked to the field, sibling paths do not conflict, and an
ancestor/descendant pair still does. The source boundary reports those
conflicts as `E009`; index expressions remain outside the place-path grammar.

### Callable bounds, lazy maps and non-exhaustive enums

The three closers that sat on the type-system boundary now behave as
declarations rather than comments:

- `#[non_exhaustive]` is stored on `EnumDecl.attributes` and emitted by the
  Rust backend. Rust itself enforces the cross-crate restriction; the
  non-Rust backends record the attribute without pretending to own a crate
  boundary.
- `v.iter().map(|x| f(x))` is an iterator chain. Python builds a generator;
  Rust keeps `Map` and only calls `collect::<Vec<_>>()` when the program asks.
  `v.map(...)` on a vector binding stays the eager vector operation.
- A generic parameter bounded by `Fn`/`FnMut`/`FnOnce` stays generic. The
  native backend emits `fn apply<F>(...) where F: Fn(i64) -> i64`, so passing a
  closure runs it instead of treating it as `i64` (SPEC 10.249-10.251).

```polyglot
fn apply<F>(f: F, x: i64) -> i64 where F: for<'a> Fn(&'a i64) -> i64 {
    f(&x)
}

fn main() -> i64 {
    let v: Vec<i64> = vec![1, 2, 3];
    v.iter().map(|x| x + 1).collect().len() as i64 + apply(|x| *x + 1, 41) - 42
}
```

C99 and WASM do not have a generic callable representation; they keep their
existing unsupported-construct errors instead of accepting the source and
emitting a wrong call.

### Multiple trait bounds on one object

`Box<dyn Shape + Label>` is a single type with a merged method table: Python
builds one dispatch object from both traits, C99 emits `pg_dyn_Shape__Label`
with one slot per distinct method, and Zig emits `DynShape__Label`. A concrete
struct must implement every bound before `Box::new` is accepted, and writing
the same bound twice is rejected at parse time, and a method declared by two
bounds is an ambiguity (E003) rather than a silently chosen slot (SPEC 10.252).

## What these plans do not do

They do not solve traits, they do not evaluate associated-type equality, and
they do not detect a data race a caller introduces in some other way. The GIL
extensions are lexical models: no helper runs Cargo, observes a real refcount,
or measures a real GIL hold time. Disjoint
splits are disjoint *by argument*: distinct fields and non-overlapping ranges,
not projections or nested collections. `rsbe_arena_simulate` is evidence for the
algorithm, not for emitted Rust. And no number in a retry or deadline plan is a
latency claim. See SPEC 10.56.
