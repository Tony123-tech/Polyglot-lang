# One Polyglot library, two callers

`math.poly` is the whole library: two `pub fn` exports, plus one private helper
that stays internal.

```sh
polyglot export examples/ffi/math.poly --out-dir build/ffi
```

That writes:

- `build/ffi/math.py` — importable and callable from Python;
- `build/ffi/math.c` + `build/ffi/math.h` — linkable from C99;
- `build/ffi/math.zig` — the Zig source wrapper.

Or write all three at once:

```sh
polyglot build examples/ffi/math.poly --all --out-dir build/ffi
```

## Call it from Python

```sh
PYTHONPATH=build/ffi python -c 'import math; print(math.add(2, 3))'
# 5
```

## Call it from C99

```c
#include "math.h"
#include <stdio.h>

int main(void) {
    printf("%lld\n", (long long)math_add(2, 3));
    return 0;
}
```

```sh
cc -std=c99 -I build/ffi runner.c build/ffi/math.c -lm -o /tmp/math_demo
/tmp/math_demo
# 5
```

Or let the exporter compile and run a smoke `main` for every export:

```sh
polyglot export examples/ffi/math.poly --backends c99 --out-dir build/ffi --run
```

## `Vec`, `Option` and `Result`

`vectors.poly` exports all three. The C99 boundary carries `Vec<i64>` as a
borrowed `poly_vec_i64` (`data`, `len`, `cap`), and `Option<i64>` /
`Result<i64, i64>` as tagged structs:

```c
#include "vectors.h"
#include <stdio.h>

int main(void) {
    int64_t data[] = {0, -1, 7};
    poly_vec_i64 v = {data, 3, 3};
    poly_option_i64 o = vectors_first_positive(v);
    printf("%d %lld\n", o.tag == poly_option_i64_some, (long long)o.payload.some);
    return 0;
}
```

```sh
cc -std=c99 -I build/ffi runner.c build/ffi/vectors.c -lm -o /tmp/vectors_demo
/tmp/vectors_demo
# 1 7
```

A `Vec` parameter is borrowed for the call; the caller keeps the buffer. A
returned `Vec` transfers ownership and the caller frees it with
`vectors_vec_i64_free`.

`Option<usize>` and `Result<i64, String>` use the same tagged-struct shape:

```c
poly_option_usize found = find_find(xs, 15);
if (found.tag == poly_option_usize_some) {
    printf("%zu\n", found.payload.some);
}
```

```c
poly_result_i64_string out = checked_checked(-3);
if (out.tag == poly_result_i64_string_err) {
    printf("%.*s\n", (int)out.payload.err.len, out.payload.err.data);
}
```

The error `poly_string` is borrowed for reading; do not pass it to a `*_free`
helper. The full contract is in [docs/ffi.md](../../docs/ffi.md).

## `#[repr(C)]` structs

A `#[repr(C)]` struct with scalar fields is mirrored as a named C typedef and
crosses by value:

```polyglot
#[repr(C)]
pub struct Point { pub x: i64, pub y: i64 }

pub fn shift(p: Point, dx: i64) -> Point { Point { x: p.x + dx, y: p.y } }
```

```c
#include "point.h"
Point shifted = point_shift(point_origin(), 5);
printf("%lld %lld\n", (long long)shifted.x, (long long)shifted.y);
```

Fields that themselves own a `String` or `Vec`, and nested structs, are refused
for C99 rather than written with an incomplete layout.

## What v1 deliberately does not export

The language supports scalar `&T`/`&mut T` **inside** a program and a
`fn(A) -> R` value as a parameter or local. Neither is a v1 foreign callback:
`polyglot ffi-check` reports `FFI001` for a reference in an exported signature
and `FFI003` for `fn(...)`, a closure, an array, a tuple, `dyn` or an enum. No
generated header declares a function-pointer parameter, and the exporter does
not write a C callback table. If a library needs a callback, keep the loop in
the caller and pass data through the exported scalar/`Vec`/`#[repr(C)]` shapes.

The header also has no `POLYGLOT_FFI_VERSION` macro yet; versioning is tracked
in [docs/remaining-work.md](../../docs/remaining-work.md).
