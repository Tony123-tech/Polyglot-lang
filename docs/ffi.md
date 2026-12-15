# The foreign-call contract (v1)

Polyglot-lang is a library language before it is an application language. The
point of the six backends is not to move a codebase into it: it is to write one
small, typed, memory-checked library and keep calling it from the runtime you
already ship — Python, C99, Zig.

This page is the contract that makes that promise checkable. The signature
checker (`compiler/analysis/ffi_surface.py`, exposed as `polyglot ffi-check`)
decides what may appear in an exported signature; the exporter
(`api/ffi_export.py`, exposed as `polyglot export`) decides what each backend
can actually write. Those are two different questions, and this page keeps them
apart.

> **Status, stated plainly.** `polyglot export examples/ffi/math.poly --out-dir
> build/ffi` writes `math.py`, `math.c` + `math.h` and `math.zig`. The Python
> module is imported and called in `tests/test_ffi_export.py`; the C source is
> compiled **and executed** in `tests/test_ffi_export_run.py` and
> `tests/test_ffi_export_structs.py`. `polyglot export ... --backends c99 --run`
> does the same from the CLI, with a generated smoke `main` or one supplied with
> `--main`. A backend that cannot carry a file refuses that backend instead of
> writing an artifact that looks complete.

## What `polyglot export` writes today

| backend | artifacts | carried today | refused or limited |
| --- | --- | --- | --- |
| Python | `<stem>.py` | the contract types in the table below: scalars, `String`, `Vec`, `Option`, `Result`, and `#[repr(C)]` structs | a signature the checker already rejects is not exported by any backend |
| C99 | `<stem>.c`, `<stem>.h` | every scalar width except `i128`/`u128` (`i8`…`i64`, `u8`…`u64`, `isize`, `usize`, `f32`, `f64`, `bool`), `String`, by-value `Vec<i64>`, `Option<i64>`, `Option<usize>`, `Result<i64, i64>`, `Result<i64, String>`, and `#[repr(C)]` structs whose fields are `i64`, `usize`, `f64` or `bool`; `--run` compiles and executes | a wider `Option`/`Result` payload, a struct field that is a `String`, `Vec`, enum or nested struct, a non-scalar struct field, `i128`/`u128`, and any signature shape `FFI001`–`FFI004` rejects; the refusal is per backend and the Python/Zig artifacts are still written |
| Zig | `<stem>.zig` | the lane's `export fn __cabi_<fn>` wrappers | not compiled here because this VM has no `zig`; the test asserts the wrapper symbol, not a build |

The Python wrapper converts at the boundary: an `Option<T>` return becomes
`None | T`, a `Result<T, E>` return returns `T` or raises `Error` with `.code`
set to `E`, and a `Vec` return becomes a list. A struct is the lane's translated
class, not a new ABI type. The C functions are renamed `<stem>_<fn>` so two
libraries can be linked into one binary without colliding.

## The export surface

Only top-level `pub fn` declarations are exported.

| declared | exported? | why |
| --- | --- | --- |
| `pub fn add(...)` at top level | yes | the one unit the contract describes |
| `fn helper(...)` | no | internal; `pub` is the boundary, not a default |
| `pub fn main(...)` | no | an entry point, not a library call |
| methods inside `impl` | no (v1) | receiver conventions are not part of v1 |
| `pub struct` / `pub enum` | as a type only | usable in a signature, never called directly |

A program may mix exported and internal functions freely; only the exported
signatures are checked. The checker reports every finding with the declaration
and the parameter or return position.

## Types that may cross

The first four columns are the language type and the backend spelling. The last
column is the ownership rule at the boundary.

| polyglot | Python | C99 | Zig | ownership at the boundary |
| --- | --- | --- | --- | --- |
| `i8`/`i16`/`i32`/`i64` | `int` | `int8_t` … `int64_t` | `i8` … `i64` | copy |
| `u8`/`u16`/`u32`/`u64` | `int` | `uint8_t` … `uint64_t` | `u8` … `u64` | copy |
| `isize`/`usize` | `int` | `ptrdiff_t`/`size_t` | `isize`/`usize` | copy |
| `f32`/`f64` | `float` | `float`/`double` | `f32`/`f64` | copy |
| `bool` | `bool` | `bool` (`<stdbool.h>`) | `bool` | copy |
| `()` | `None` | `void` | `void` | — |
| `String` | `str` | `poly_string { const char *data; size_t len; }` | `[]const u8` | parameter borrowed for the call; a returned `String` is copied to a caller-owned `poly_string` and freed with `<stem>_string_free` |
| `Option<i64>` | `int \| None` | `poly_option_i64` (tag + `some` payload) | `?i64` | copy of `i64` |
| `Option<usize>` | `int \| None` | `poly_option_usize` (tag + `size_t` payload) | `?usize` | copy of `usize` |
| `Result<i64, i64>` | `int`, raising `Error` on `Err` | `poly_result_i64_i64` (tag + `ok`/`err`) | `i64!i64` | copy of `i64` |
| `Result<i64, String>` | `int`, raising `Error` with the string on `Err` | `poly_result_i64_string` (tag + `ok`/`poly_string err`) | `i64![]const u8` | `ok` copied; `err` is a non-owning pointer in the tagged struct, borrowed for reading only |
| `Vec<i64>` | `list[int]` | `poly_vec_i64` (pointer + length + capacity) | `[]i64` | parameter borrowed; a returned `Vec` transfers ownership and is freed with `<stem>_vec_i64_free` |
| `#[repr(C)] struct` | the lane's class | `typedef struct { ... } Name` with the declared fields | `extern struct` | by value; C99 carries only `i64`, `usize`, `f64` and `bool` fields today |

`T` in an `Option<T>`/`Result<T, E>` row must itself have a mapping. Wider
instantiation, `Option<Option<T>>`, a nested container such as `Vec<Vec<T>>`,
and `i128`/`u128` are outside the v1 table and are reported as `FFI003`.

### Structs

A struct is exportable only with `#[repr(C)]`, no generic parameters, and
fields that are themselves exportable. Field order is the declared order; the
exporter must not reorder, pack or insert padding beyond what the C ABI dictates.

The **checker** accepts a nested `#[repr(C)]` struct field when every leaf is
exportable, and it accepts `String`/`Vec` fields because the language can own
them. The **C99 exporter** is narrower: it mirrors only `i64`, `usize`, `f64`
and `bool` fields, because it has no struct-level drop helper. A struct with a
`String`, `Vec`, enum or nested struct field is refused *for C99*, not silently
written with an incomplete layout; the Python and Zig artifacts for the same
file are still written. This is the one place where the checker's answer and a
backend's capability deliberately differ, and the refusal names the backend.

There is no `#[repr(C)]` struct-field `drop` helper in v1, because no backend
writes a heap-owning C struct field yet. If that changes, the helper and its
ownership rule must be added to this page before the field is carried.

### Ownership

- Scalars, `Option` and `Result` payloads are copied at the boundary.
- A `Vec<i64>` parameter is borrowed for the call: the caller keeps the buffer
  and must not free it while the callee runs. The generated C function does not
  free a parameter's buffer.
- A returned `Vec<i64>` transfers ownership. C callers free it with
  `<stem>_vec_i64_free`; the Python wrapper returns a list and does not expose
  the C header.
- A returned `String` is copied into a caller-owned `poly_string`; free it with
  `<stem>_string_free`. A `String` parameter is borrowed for the call only.
- A `Result<i64, String>` carries the error string without an extra copy. The
  `poly_string` inside the error variant is borrowed for reading only; do **not**
  pass it to `<stem>_string_free`, because the lane may point at a static
  literal.
- A `#[repr(C)]` struct with scalar fields is passed by value and copied in both
  directions. There is no struct-level drop obligation in the C99 lane yet.
- Every scalar width keeps its exact C width: `i8`/`i16`/`i32` become
  `int8_t`/`int16_t`/`int32_t`, `u8`/`u16`/`u32` their unsigned counterparts,
  `f32` becomes `float`, and `isize` becomes `ptrdiff_t`. Integer literals get
  the matching C suffix, so `1u8 + 255u8` wraps at 8 bits instead of widening
  to `int`.
- `panic("message")` in an exported function lowers to `fprintf(stderr, ...)`
  followed by `abort()`. It does not unwind across the C boundary; the caller
  observes a non-zero exit rather than a C++ exception.
- The language's borrow checker does not run across the boundary. A foreign
  caller can hold a stale `Vec` header exactly as a C caller can hold a stale
  pointer; the contract makes the obligation explicit rather than pretending a
  lifetime survives.

## What is refused

| refused | code | reason |
| --- | --- | --- |
| `&T`, `&mut T` | `FFI001` | a lifetime cannot cross; the caller has no way to honour it |
| generic function or generic struct instantiation | `FFI002` | v1 has no monomorphised export, so the caller cannot name the type |
| `[T]`, `[T; N]`, tuples, `dyn`, closures, `fn(...)` | `FFI003` | no v1 mapping exists |
| a struct without `#[repr(C)]` | `FFI004` | field order is not guaranteed |
| two exported functions with the same name | `FFI005` | the foreign symbol would collide |
| an enum | `FFI003` | tagged layouts are not vetted in v1; use a `#[repr(C)]` struct plus a small integer tag |

Two distinctions prevent false expectations:

- A scalar `&T`/`&mut T` **is** a supported language feature inside a program
  (SPEC 8.23.39): a C99 function parameter can be a real pointer to a scalar.
  `FFI001` is about a reference in an **exported signature**, where a foreign
  caller would have to invent the lifetime.
- A `fn(A) -> R` **is** a supported language value, including a C function
  pointer parameter and local (SPEC 8.23.39). That does not make callbacks
  exportable: `fn(...)` in an FFI signature is `FFI003`, and no generated header
  declares a function-pointer parameter.

The checker reports every finding with the declaration and the parameter or
return position, because that is the sentence a library author needs to act on.

## Symbols and versioning

- One exported function becomes one symbol named `<stem>_<fn>`. Internal
  implementation names ending in `__impl` are not part of the contract.
- C99 exports use the C ABI and a standalone header with an include guard
  derived from the stem. The generated source is compiled with `cc -std=c99`
  when `--run` is used.
- The header does **not** yet carry a `POLYGLOT_FFI_VERSION` macro. An
  incompatible change to a mapping is caught by reading this page and by the
  exporter tests, not by a machine-readable version in the header. Adding that
  macro, and refusing a mismatched one, is open work in
  [remaining-work.md](remaining-work.md).
- Python exports keep the declared name (`from math import add`), with the
  module name taken from the file stem. Zig exports keep the lane's
  `__cabi_<fn>` spelling.

## Worked example

`examples/ffi/math.poly` is the shipped sample: `add`, `clamp` and
`first_positive` (`Vec<i64> -> Option<i64>`), all exportable, plus one internal
helper that is not part of the surface.

```sh
polyglot ffi-check examples/ffi/math.poly     # validate the export surface
python tools/ffi_check.py                     # the same rules over examples/ffi
polyglot export examples/ffi/math.poly --out-dir build/ffi
```

A failing file exits `1`; an unparsable file exits `2`. `--json` prints the
findings as objects for an editor or CI annotation. `polyglot export --run`
returns the process exit code of the compiled smoke program.

## Not in v1

Callbacks and function pointers, async exports, multiple return values,
zero-copy `&str` views, exported enums, and a struct-level drop helper. A panic
in an exported function aborts with its message on stderr; it never unwinds into
the foreign caller. Each of these needs a mapping that a caller can reason about
without reading the exporter's source; none of them has one yet.

## Roadmap, in order

1. ~~Python extension export~~ — **landed as a module, not an extension**:
   `polyglot export` writes `<stem>.py` and the tests import it. A compiled
   extension is still open.
2. C99 export — **all scalar widths except `i128`/`u128`, `String`, `Vec<i64>`,
   `Option<i64|usize>`, `Result<i64, i64|String>`, `#[repr(C)]` scalar-field
   structs, `panic` and or/binding patterns in `match` landed**, with the
   matching free helpers and a compiler-executed test for each shape.
   Heap-owning struct fields, nested struct fields and wider payloads are still
   refused.
3. Zig export — **source landed**; compiling it needs a `zig` toolchain and a
   `build.zig`, neither of which this VM has.
4. Add the header version macro and a mismatch check; fuzz the boundary itself
   by calling the generated Python module with extreme arguments and comparing
   against the lane's direct result, then run the C99 header through the
   sanitizer lane.

The exporter is the honest state of the art: a backend either writes an
artifact the tests exercise, or refuses with the reason printed.
