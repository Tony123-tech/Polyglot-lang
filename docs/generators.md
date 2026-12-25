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
regression `test_yield_from_forwards_sent_values` pins that contract on all five
lanes: a value sent through the outer generator reaches the inner one and comes
back as the next element.

## Delegation in the shared-lowering lanes

The lanes do not share one generator runtime, so delegation is a compiler
question as well as a runtime one. Three pieces make it work, and each of them
is a place where `yield from` could quietly turn into something else:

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

C99 and Zig preserve delegation through their stackful carriers, and WASM
drives the inner frame lazily with `__gen_extend`; each forwards the caller's
sent value to the child. The native Rust lane keeps the child
`PolyglotGenerator<T>` in the generated body, calls `resume()` once, then loops:
each child item is sent out, each caller `send` is forwarded into the child
with `send`, and completion ends the outer loop.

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
| Zig | Suspended frame: a `pc` switch over a heap frame of locals; no stack switching | `i64`, `f64`, `bool`, `String` | The WASM model, so every target Zig can emit runs it; the body is compiled into states |
| WASM | Suspended frame: pc dispatch loop, step table, live locals spilled at each yield; no stack switching | One element type per generator; scalar `i64`, `f64`, `bool` or `String`, or a tuple of `i64` fields | A nested call adds states only when it reaches a yield; `yield from` drives the inner generator lazily with `__gen_extend` |
| Native | Thread-backed `PolyglotGenerator<T>`: two rendezvous channels between the caller and a worker thread | `Send + Default` owned types: `i64`, `f64`, `bool`, `String`, `Vec<T>` | Generator functions stay Rust-side (no `#[pyfunction]` export); tuple elements, generic generators and generator methods are refused by name |

C99 uses `ucontext` where it is available because the body can then keep
loops, `break`, early `return`, and nested calls without a state machine. Apple
platforms do not provide a usable `ucontext`, so the emitted runtime carries the
generator on a dedicated pthread instead. Windows uses one fiber per generator.
The thread carrier counts its handshake (`produced`/`taken`/`resumed`) rather
than toggling a pending/ack flag: a thread keeps running as soon as its value is
taken, so a `yield` returns only once the caller has both taken this value and
staged the next resume. Without that, `let got = yield 1;` would read a `sent`
that has not been written yet and a `send(7)` would land one step late.
The generated code emits the carrier's dispose at the owning binding's scope
exit. Advancing after completion only returns `None`; the stack remains
allocated until the generator value itself is dropped.

Zig takes the frame route rather than a stack switch. A generator is a heap
struct holding its locals and a `pc`; `pg_<fn>_step` switches on the `pc`, a
`yield` stores its value on the generator and returns, and the next `resume`
re-enters the switch. `while`, `loop`, `if`/`else`, `for i in a..b`, `for x in
<generator>` and `for x in <vec>` are lowered into states, so `break` and
`continue` become edges of the `pc` graph — including the state that disposes
the inner generator it breaks out of — and nothing of the host stack has to
survive between two yields.

Two of those loops needed a type the frame had to keep. A `for` over a
generator that arrives as a parameter (`values: Iterator<i64>`) asks the
parameter list for the element, because nothing in the body binds it; a `for`
over a local `Vec` stores a pointer to the vector and an index in the frame
instead of copying the buffer, so the vector stays owned by the binding that
made it and the loop body reads `items()[i]` one element per state.

The old lowering saved registers in naked assembly and asked x86-64 Linux for a
guard page with `std.os.linux.mprotect`, which made every generator-bearing
program a compile error everywhere else. Being architecture-free is the point of
the rewrite: the same emitted source now builds for x86-64, arm64, Linux and
macOS. The price is the same one WASM pays — the body really is a state machine,
so shapes that only exist inside a running expression are refused by name:
`yield` in an expression position, `yield from` as a `let` initialiser, `defer`,
a nested `item`, and a `for` over anything that is not a generator, a range or
a local `Vec`.

Printing goes through a four-line writer instead of `std.debug.print`. The debug
printer pulls in the debug Io singleton — threads, TLS, libc streams — which left
a shared library with libc symbols an embedding process may not export (on darwin
that showed up as `undefined symbol: _stdout`). After the change, a generator
program's whole import list on aarch64-macOS is `write`, `mmap`/`munmap`,
`memcpy`, `memset` and `exit`; on Linux without libc it is empty.

WASM has no stack to switch, so each generator is a state machine. The frame
holds `pc`, one element slot, the suspended result, and the locals that are live
at each suspend point; liveness is instruction-precise (see SPEC 10.300). A
generator carries one element type (`i64`, `f64`, `bool`, `String`, or a tuple
of `i64` fields). A tuple of `i64` fields is represented as a pointer to
consecutive eight-byte fields in the data segment, which is enough for
`for (a, b) in pairs()`. `yield from` is lazy: the outer step advances the
delegated generator once, stores its element, and forwards the sent value.

Native Rust lowers a generator to a separate worker thread. The channels are
synchronous rendezvous channels of capacity zero, so each `yield` blocks the
worker until the caller resumes it, and each `resume`/`send` blocks the caller
until the worker yields or finishes. Dropping the generator closes its input
channel and joins the worker, so an early `break` stops the generator and does
not leak its thread.

## Boundaries

- Tuple generator elements lower on Python and WASM only. C99, Zig and native
  refuse them by name, so `zip` is not in `std:iter`; `skip_while`,
  `enumerate_sum`, `chain`, and `take_while` run on the four non-native lanes.
- A function-typed parameter is refused by WASM (`TypeFn`), so the one helper
  that takes one -- `fold(values, start, step)` -- lives in `std:iter_fn`
  instead of `std:iter`. `std:iter_fn` is a Python/C99/Zig module by
  construction. `std:iter` no longer runs on WASM since it grew helpers that
  read a `Vec` through a runtime index (`count_distinct` scans what it has
  kept): the WASM lane folds vectors at compile time, so the module refuses to
  build there. Python, C99 and Zig run all of it; the three WASM cases in
  `tests/test_std_iter_stdlib.py` are `xfail`, tracked as `wasm-1` in
  [skipped-items.md](skipped-items.md).
- Async generators are outside the surface. An `async` function that yields is
  rejected rather than silently treated as a synchronous generator.
- The annotation check is shape-only: it requires `Iterator<T>` or
  `Generator<T>` with a type argument, but does not yet unify `T` with every
  yielded expression. A mismatch can surface later as a lane type error.
- A `for` loop that `break`s stops advancing immediately; the suspended frame
  is not resumed to completion. The carrier is reclaimed at the owning
  binding's scope exit, not by the `break` itself.
- There is no scheduler and no preemption; `#[parallel]` does not split a
  generator body. The native lane runs the body on a worker thread owned by the
  generator handle and synchronizes each step; the other lanes resume on the
  caller thread.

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
- `tests/test_native_generators.py` also holds native-marked generator tests
  (skipped when cargo is absent) and fast Rust-codegen assertions for
  `PolyglotGenerator<T>`, `yield from`, and the non-export boundary.
- SPEC 10.297, 10.300, 10.301, and 8.23.43 define the surface, frame plan,
  native carrier, and `yield from` forwarding contract.
