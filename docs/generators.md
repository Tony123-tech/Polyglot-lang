# Generators, `yield`, and `yield from`

A generator is a function whose body suspends at `yield` and resumes where it
stopped. Polyglot exposes the surface through `Iterator<T>` (and the accepted
`Generator<T>` spelling), `resume()`, `send(value)`, `yield`, and `yield from`.
There is no separate runtime trait to implement and no hand-written state
machine in a program.

```polyglot
fn echo() -> Iterator<i64> {
    let got: i64 = yield 1;
    yield got + 1;
}

fn relay() -> Iterator<i64> { yield from echo(); }

fn main() -> i64 {
    let it: Iterator<i64> = relay();
    let a: Option<i64> = it.resume();   // Some(1)
    let b: Option<i64> = it.send(7);    // Some(8), delivered to echo
    let c: Option<i64> = it.resume();   // None
    match a { Some(v) => v, None => -1 }
}
```

`resume()` answers `Some(element)` for each yielded element and `None` after the
function returns. `send(value)` is the value of the `yield` expression that
produced the current element, and forwards through any `yield from` layer. A
`for value in generator()` loop is the same protocol with the sent value fixed:
it advances until `None`. Calling `send` before the first `resume` is outside
the documented contract; the lanes do not promise to store that value.

`yield from inner()` delegates resume, send, and completion to `inner`. The
regression `test_yield_from_forwards_sent_values` pins that contract on all four
lanes: a value sent through the outer generator reaches the inner one and comes
back as the next element.

## Delegation in the shared-lowering lanes

The lanes built on `compiler/lowering` (Python, C99, Zig) do not share the
runtime of the four backends above, so delegation there is a compiler question,
not a runtime one. Three pieces make it work, and each of them is a place where
`yield from` could quietly turn into something else:

- **The IR keeps it.** `yield from x` lowers to `irl.EYieldFrom`, never to a
  `yield` plus a loop. Flattening at lowering time would lose two things that
  only the child frame knows: the completion value, and which expression a
  `send` must resume.
- **The frame plan knows it.** In `compiler/ir/suspend.py` a delegation is a
  suspend point of kind `yield_from`, flagged `delegate`. Its live set contains
  the child handle whether or not anything reads that handle again, because the
  next resume of the outer frame advances the child; a frame that spilled only
  the eventually-read locals would resume a dangling handle.
  `suspend_frame_layout` lists those points under `delegates`, which is the
  program counter set a resume has to route into a child instead of into its own
  state.
- **The Python lane delegates to CPython.** It emits `yield from`, so resume,
  send, and close forwarding are CPython's, not ours. The lane only has to
  declare which functions are generators.

The C99 and Zig lanes refuse a generator outright, delegation included, with
`a generator needs a suspended frame, which this lane does not model`. The
refusal is deliberately the same message for `yield` and `yield from`: what is
missing is the frame, and naming a second cause would send a reader looking for
a delegation-specific bug.

### What a delegating frame has to spill

| Point | Spilled | Why |
| --- | --- | --- |
| `yield` | Locals read after the suspension | They are not on a stack that survives |
| `yield from` | The same, plus the child handle | The next resume advances the child |
| `await` | The awaited result temporary | The reader is the following `let` |

### Two rules worth knowing

A function declared `Iterator<T>` **is** a generator even when its body has no
`yield` at all. Both backends therefore emit an unreachable `yield` for it:
CPython decides generator-ness by compiling the body, so `fn empty() ->
Iterator<i64> { }` would otherwise be a plain function returning `None`, and
`yield from empty()` would delegate to a non-iterable. This is why an empty
delegation is tested rather than assumed.

`Iterator<T>` declares the element type only, so the completion value of a
delegated frame is typed as unit: `let r = yield from inner();` binds `None`.
Writing a value tail into a generator (`{ yield 1; 42 }`) is rejected, because
there is nowhere in the annotation to say what `42` would be. Delegation still
forwards that value at run time; the surface just cannot spell it yet, and
adding a second parameter (`Iterator<T, R>`) would touch every backend that reads
`args[0]` as the element.

Consumer shapes are part of the contract too. `loop { match g.resume() { Some(v)
=> ..., None => break } }` puts an expression in a block tail and a `break`
inside a match arm; both have to lower as statements, or the loop loses its
`match` and spins. `tests/test_generator_delegate.py` runs those shapes on the
reference and on the Python lane and requires identical output.

## Lane implementations

| Lane | Execution model | Element types | Notes |
| --- | --- | --- | --- |
| Python | Native Python generator; `yield from` maps to Python delegation | Any type the Python lane carries | Smallest generated code; semantics follow CPython's generator protocol |
| C99 | Stackful coroutine: POSIX `ucontext`, Win32 fibers, pthread carrier on Apple | 64-bit scalar frame; typed wrapper reinterprets `i64`/`f64`/`bool`/`String` | 512 KiB stack, ordinary control flow inside the body |
| Zig | Libc-free same-thread stackful coroutine with an x86_64 register switch | `i64`, `f64`, `bool`, `String` | 512 KiB heap stack plus a guard page; non-x86_64-Linux targets are a compile error |
| WASM | Suspended frame: pc dispatch loop, step table, live locals spilled at each yield; no stack switching | One element type per generator; scalar `i64` or a tuple of `i64` fields | A nested call adds states only when it reaches a yield; `yield from` drives the inner generator lazily with `__gen_extend` |

C99 uses `ucontext` where it is available because the body can then keep
loops, `break`, early `return`, and nested calls without a state machine. Apple
platforms do not provide a usable `ucontext`, so the emitted runtime carries the
generator on a dedicated pthread instead. Windows uses one fiber per generator.
The generated code emits the carrier's dispose at the owning binding's scope
exit. Advancing after completion only returns `None`; the stack remains
allocated until the generator value itself is dropped.

Zig makes the same trade without libc: it allocates a page-aligned stack, places
a guard page below it, and saves the callee-saved registers plus the stack
pointer in `PgCtx`. `yield` swaps to the caller and the next `resume` swaps back.
The runtime is deliberately restricted to x86_64 Linux; any other target fails
at comptime with a named error rather than silently emitting wrong code.

WASM has no stack to switch, so each generator is a state machine. The frame
holds `pc`, one element slot, the suspended result, and the locals that are live
at each suspend point; liveness is instruction-precise (see SPEC 10.300). A
generator carries one element type. A tuple of `i64` fields is represented as a
pointer to consecutive eight-byte fields in the data segment, which is enough
for `for (a, b) in pairs()`. `yield from` is lazy: the outer step advances the
delegated generator once, stores its element, and forwards the sent value.

## Boundaries

- Tuple generator elements lower on Python and WASM only. C99 and Zig refuse
  them by name, so `zip` is not in `std:iter`; `skip_while`, `enumerate_sum`,
  `chain`, and `take_while` run on all four lanes.
- A function-typed parameter is refused by WASM (`TypeFn`), so the one helper
  that takes one -- `fold(values, start, step)` -- lives in `std:iter_fn`
  instead of `std:iter`. `std:iter` keeps its promise that every helper runs on
  every lane; `std:iter_fn` is a Python/C99/Zig module by construction.
- Async generators are outside the surface. An `async` function that yields is
  rejected rather than silently treated as a synchronous generator.
- The annotation check is shape-only: it requires `Iterator<T>` or
  `Generator<T>` with a type argument, but does not yet unify `T` with every
  yielded expression. A mismatch can surface later as a lane type error.
- A `for` loop that `break`s stops advancing immediately; the suspended frame
  is not resumed to completion. The carrier is reclaimed at the owning
  binding's scope exit, not by the `break` itself.
- Generators are same-thread. There is no scheduler, no preemption, and no
  cross-thread resume; `#[parallel]` does not split a generator body.

## Verification

- `tests/test_generator_red_priority.py` pins nested iteration, completion,
  tuple elements and `zip` where supported, and send forwarding through
  `yield from` on all four lanes.
- `tests/test_generator_delegate.py` runs delegation on the reference and on the
  shared-lowering Python lane and requires the same output: replay after
  completion, three levels, send across the boundary, an empty child, a child
  produced inside a branch, and a consumer that breaks out early.
- `tests/test_suspend_frame.py` pins the delegation point in the frame plan: its
  kind, the spilled child handle, the element type it hands upward, and the
  `delegates` program counters in the layout.
- `tests/test_yield_python_lane.py` covers the Python generator surface and
  invalid annotations.
- SPEC 10.297, 10.300, and 8.23.43 define the surface, frame plan, and
  `yield from` forwarding contract.
