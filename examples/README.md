# Examples

Every file here runs with the Python backend, no toolchain required:

```sh
polyglot run examples/hello.poly
```

## Start here

| File | What it shows |
| --- | --- |
| `hello.poly` | Smallest possible program: one function and `main()` |
| `tour/*.poly` | The six files from the [five-minute tour](../docs/tour.md) |
| `vec_ops.poly` | Creating, mutating, sorting and indexing a `Vec` |
| `option_result.poly` | `Option`, `Result`, `?` and `if let` |
| `string_ops.poly` | String creation, splitting, joining and searching |
| `fib.poly` | Recursion and a `for` loop |
| `hashmap.poly` | `HashMap` key/value storage |
| `terminates.poly` | A `#[terminates]` function proven total by the checker |
| `yield_demo.poly` | `yield` in a generator returning `Iterator<i64>`, consumed by `for` (Python lane) |
| `ffi/math.poly` + `ffi/vectors.poly` | Export a library to Python, C99 and Zig; see `ffi/README.md` |
| `language_edges.poly` | Nested struct patterns, a scalar `&mut` write-back, `Option` helpers, `&dyn`, a function-pointer value and `std::cmp` in one program (Python lane) |
| `gui/hello.poly` | A window drawn from scratch: software raster, embedded 8x8 font, widget tree, focus/hover state; writes `build/gui_hello.ppm` |
| `gui/window.poly` | The same stack in a real platform window via `polyglot window` (X11 presenter tested; Win32/Cocoa source shipped) |

## Things people actually build

| File | What it does |
| --- | --- |
| `csv_sum.poly` | Writes a small CSV, reads it back, sums a numeric column with `Result` |
| `word_count.poly` | Counts word frequencies with two parallel `Vec`s |
| `cli_report.poly` | A tiny report tool: file stats, line count, longest line |
| `llm_mock.poly` | Offline LLM mock example |

## Experimental backends

| File | What it shows |
| --- | --- |
| `zig_parallel_simd.poly` | `#[parallel]` loops and `Simd4<f64>` on the Zig backend |
| `zig_intrinsics.poly` | `popcount!`/`bswap!`/`bitcast!` and a `#[packed]` header on the Zig backend |

The Zig example needs a Zig toolchain and is documented in
[docs/advanced.md](../docs/advanced.md).
