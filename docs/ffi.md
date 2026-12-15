# The foreign-call contract (v1)

Polyglot-lang is a library language before it is an application language. The
point of the six backends is not to move a codebase into it: it is to write one
small, typed, memory-checked library and keep calling it from the runtime you
already ship — Python, C99, Zig.

This page is the contract that makes that promise checkable. It is normative
for the exporter, and it is already enforced for signatures by
`polyglot ffi-check` (source: `compiler/analysis/ffi_surface.py`).

> **Status, stated plainly.** The signature contract, its checker and the
> exporter exist. `polyglot export examples/ffi/math.poly --out-dir build/ffi`
> writes `math.py`, `math.c` + `math.h` and `math.zig`; the generated Python
> module is imported and called in `tests/test_ffi_export.py`, and the C source
> is compiled **and executed** in `tests/test_ffi_export_run.py` and
> `tests/test_ffi_export_structs.py`; the CLI can do the same with
> `polyglot export ... --backends c99 --run`. What each backend
> can carry is a smaller question than what the contract allows — the matrix
> below is the answer, and a backend that cannot carry a file refuses it instead
> of writing a file that looks complete.

## What `polyglot export` writes today

| backend | artifacts | carried today | refused or limited |
| --- | --- | --- | --- |
| Python | `<stem>.py` | scalars, `String`, `Vec`, `Option`, `Result` | none for the contract types; the module imports the lane's runtime helpers from `backends.python.translator` |
| C99 | `<stem>.c`, `<stem>.h` | every scalar width (`i8`…`i64`, `u8`…`u64`, `isize`, `usize`, `f32`, `f64`, `bool`), `String`, by-value `Vec<i64>`, `Option<i64>`, `Option<usize>`, `Result<i64, i64>`, `Result<i64, String>`, `#[repr(C)]` structs with scalar fields, and `match` arms with or-patterns, guards and binding patterns; `--run` compiles and executes | an `i128`/`u128` literal the lane has no C type for, a struct field that is itself a `String`, `Vec` or struct, or a wider `Option`/`Result` payload, is refused for this backend |
| Zig | `<stem>.zig` | the lane's `export fn __cabi_<fn>` wrappers | not compiled here (this VM has no `zig`); the test asserts the wrapper symbol, not a build |

The Python wrapper converts at the boundary: `Option<T>` becomes `None | T`,
`Result<T, E>` returns `T` or raises `Error` with `.code` set to `E`, and a
`Vec` return is a list. The C functions are renamed `<stem>_<fn>` so two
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
signatures are checked.

## Types that may cross

| polyglot | Python | C99 | Zig | ownership at the boundary |
| --- | --- | --- | --- | --- |
| `i8`/`i16`/`i32`/`i64` | `int` | `int8_t` … `int64_t` | `i8` … `i64` | copy |
| `u8`/`u16`/`u32`/`u64` | `int` | `uint8_t` … `uint64_t` | `u8` … `u64` | copy |
| `isize`/`usize` | `int` | `ptrdiff_t`/`size_t` | `isize`/`usize` | copy |
| `f32`/`f64` | `float` | `float`/`double` | `f32`/`f64` | copy |
| `bool` | `bool` | `bool` (`<stdbool.h>`) | `bool` | copy |
| `()` | `None` | `void` | `void` | — |
| `String` | `str` | `poly_string` (UTF-8 bytes + length) | `[]const u8` | copied in, copied out; caller-owned |
| `Option<i64>` | `int \| None` | `poly_option_i64` (tag + `some` payload) | `?i64` | copy of `i64` |
| `Option<usize>` | `int \| None` | `poly_option_usize` (tag + `size_t` payload) | `?usize` | copy of `usize` |
| `Result<i64, i64>` | `int`, raising the error as an exception | `poly_result_i64_i64` (tag + `ok`/`err`) | `i64!i64` | copy of `i64` |
| `Result<i64, String>` | `int`, raising the error as an exception | `poly_result_i64_string` (tag + `ok`/`poly_string err`) | `i64![]const u8` | `ok` copied; `err` borrowed for the call and copied to the caller-owned `poly_string` |
| `Vec<i64>` | `list[int]` | `poly_vec_i64` (pointer + length + capacity) | `[]i64` | parameter borrowed; return transfers to the caller |
| `#[repr(C)] struct` | a generated class with attributes | `typedef struct { ... } Name` with the declared scalar fields | `extern struct` | by value; scalar fields only |

`T` in the table must itself be one of the rows above; the rules are recursive.

### Structs

A struct is exportable only with `#[repr(C)]`, no generic parameters, and
fields that are themselves exportable. Field order is the declared order; the
exporter must not reorder, pack or insert padding beyond what the C ABI dictates.

A struct may contain `String` or `Vec` fields. When it does, the exporter must
emit `<module>_<Struct>_drop`, and the caller must call it once; without that
call the contained allocations leak. That helper is part of the contract, not
an optimisation.

The C99 exporter currently mirrors only `#[repr(C)]` structs whose fields are
`i64`, `usize`, `f64` or `bool`. A struct with a `String`, `Vec`, enum or nested
struct field is refused for C99 rather than written with an incomplete layout;
the Python and Zig artifacts are still written for the same file.

### Ownership

- Scalars, `String`, `Option` and `Result` payloads are copied at the boundary.
- A `Vec<i64>` parameter is borrowed for the call: the caller keeps the buffer
  and must not free it while the callee runs. The generated C function does not
  free a parameter's buffer.
- A returned `Vec<T>` transfers ownership. C and Zig callers free it with
  `<module>_vec_<T>_free`; the Python wrapper frees it when the list is
  garbage-collected. Today the C99 lane can build only `Vec<i64>`, so that is
  the only vector type the C header declares.
- A returned `String` is copied into a caller-owned `poly_string`; free it with
  `<module>_string_free`. A `String` parameter is borrowed for the call only.
- A `Result<i64, String>` carries an error string without an extra copy. The
  `poly_string` inside the result is borrowed for reading only; do not pass it
  to `<module>_string_free`, because the lane may point at a static literal.
- A `#[repr(C)]` struct with scalar fields is passed by value and copied at both
  directions. The C99 exporter does not emit struct fields that own heap
  allocation, so there is no struct-level drop obligation in this lane yet.
- Every scalar width keeps its exact C width: `i8`/`i16`/`i32` become
  `int8_t`/`int16_t`/`int32_t`, `u8`/`u16`/`u32` their unsigned counterparts,
  `f32` becomes `float`, and `isize` becomes `ptrdiff_t`. Integer literals get
  the matching C suffix, so `1u8 + 255u8` wraps at 8 bits instead of widening
  to `int`.
- `panic("message")` in an exported function lowers to `fprintf(stderr, ...)`
  followed by `abort()`. It does not unwind across the C boundary, and the
  caller observes a non-zero exit rather than a C++ exception.
- The language's borrow checker does not run across the boundary. A foreign
  caller can hold a stale `Vec` header exactly as a C caller can hold a stale
  pointer; the contract makes the obligation explicit rather than pretending a
  lifetime survives.

## What is refused

| refused | code | reason |
| --- | --- | --- |
| `&T`, `&mut T` | `FFI001` | a lifetime cannot cross; the caller has no way to honour it |
| generic function or generic struct instantiation | `FFI002` | v1 has no monomorphised export, so the caller cannot name the type |
| `[T]`, `[T; N]`, tuples, `dyn`, closures, unknown nominal types | `FFI003` | no v1 mapping exists |
| a struct without `#[repr(C)]` | `FFI004` | field order is not guaranteed |
| two exported functions with the same name | `FFI005` | the foreign symbol would collide |
| an enum | `FFI003` | tagged layouts are not vetted in v1; use a `#[repr(C)]` struct plus a small integer tag |

The checker reports every finding with the declaration and the parameter or
return position, because that is the sentence a library author needs to act on.

## Symbols and versioning

- One exported function becomes one symbol named `<module>_<fn>`.
- C99 and native exports use the C ABI (`extern "C"`, `#[no_mangle]` behaviour).
- The generated header carries `POLYGLOT_FFI_VERSION 1`. An incompatible change
  to a mapping bumps that integer; a caller can refuse a header it does not
  understand instead of silently misreading a struct.
- Python exports keep the declared name (`from math import add`), with the
  module name taken from the file stem.

## Worked example

`examples/ffi/math.poly` is the shipped sample: `add`, `clamp`, and
`first_positive` (`Vec<i64> -> Option<i64>`), all exportable, plus one internal
helper that is not part of the surface.

```sh
polyglot ffi-check examples/ffi/math.poly     # validates the export surface
python tools/ffi_check.py                     # the same rules over examples/ffi
```

A failing file exits `1`; an unparsable file exits `2`. `--json` prints the
findings as objects for an editor or CI annotation.

## Not in v1

Callbacks and function pointers, async exports, multiple return values,
zero-copy `&str` views, and exported enums. A panic in an exported function
aborts with its message on stderr; it never unwinds into the foreign caller. Each of these needs a
mapping that a caller can reason about without reading the exporter's source;
none of them has one yet.

## Roadmap, in order

1. ~~Python extension export~~ — **landed as a module, not an extension**:
   `polyglot export` writes `<stem>.py` and the tests import it. A compiled
   extension is still open.
2. C99 export — **all scalar widths, `String`, `Vec<i64>`, `Option<i64|usize>`,
   `Result<i64, i64|String>`, `#[repr(C)]` scalar-field structs, `panic` and
   or/binding patterns in `match` landed**,
   with the matching free helpers and a compiler-executed test for each shape.
   Heap-owning struct fields and wider payloads are still refused.
3. Zig export — **source landed**; compiling it needs a `zig` toolchain and a
   `build.zig`, neither of which this VM has.
4. Fuzz the boundary itself: call the generated Python module with extreme
   arguments and compare against the lane's direct result, then run the C99
   header through the existing sanitizer lane.

The exporter is the honest state of the art: a backend either writes an
artifact the tests exercise, or refuses with the reason printed.
