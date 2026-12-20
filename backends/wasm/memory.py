"""Linear-memory support for the WASM subset backend.

The compute-only subset had no memory at all, so every value had to be a
scalar. String literals need a home, and host bindings need a way to hand
buffers back and forth, so the module now owns one linear memory:

* offsets 0..8 are reserved so a null pointer never aliases a string;
* string literals are packed into the data segment as ``[i32 len][bytes]``;
* the heap starts after the data segment, 8-byte aligned;
* ``__poly_alloc`` is a first-fit allocator over 16-byte block headers
  (``[size][next]``) with a free list, so ``polyglot_free`` recycles blocks
  instead of leaking them for the lifetime of the instance.

All helpers are exported under the ``polyglot_*`` prefix so a JS or Python
host can drive the module without knowing the internal names.
"""

from __future__ import annotations

HEADER_SIZE = 16
ALIGNMENT = 8
NULL_RESERVED = 8


def align(value: int, alignment: int = ALIGNMENT) -> int:
    """Round ``value`` up to a multiple of ``alignment``."""
    if alignment <= 0:
        raise ValueError("alignment must be positive")
    return (value + alignment - 1) // alignment * alignment


def literal_layout(literals: dict[str, int], base: int = NULL_RESERVED) -> int:
    """Assign offsets to string literals and return the end of the data area.

    The ``literals`` mapping is mutated in place: each distinct string gets
    ``[i32 len][utf-8 bytes]`` starting at ``base``.
    """
    cursor = base
    for text in sorted(literals, key=lambda item: (len(item), item)):
        literals[text] = cursor
        cursor += 4 + len(text.encode("utf-8"))
    return cursor


def _escape_bytes(data: bytes) -> str:
    return "".join(f"\\{byte:02x}" for byte in data)


def render_data_segment(literals: dict[str, int], end: int) -> str:
    """Render one ``(data ...)`` segment holding every string literal."""
    blob = bytearray(end)
    for text, offset in literals.items():
        if offset == 0:
            continue
        encoded = text.encode("utf-8")
        blob[offset : offset + 4] = len(encoded).to_bytes(4, "little")
        blob[offset + 4 : offset + 4 + len(encoded)] = encoded
    return f'  (data (i32.const 0) "{_escape_bytes(bytes(blob))}")'


def heap_pages(heap_base: int) -> int:
    """Initial memory size: the data segment plus one spare page."""
    return max(1, align(heap_base, 65536) // 65536 + 1)


def host_imports() -> list[str]:
    """Host print imports. ``env`` keeps the module runnable under wasmtime."""
    return [
        '  (import "env" "__poly_print_i64" (func $__poly_print_i64 (param i64)))',
        '  (import "env" "__poly_print_bool" (func $__poly_print_bool (param i32)))',
        '  (import "env" "__poly_print_str" (func $__poly_print_str (param i32 i32)))',
        '  (import "env" "__poly_print_f64" (func $__poly_print_f64 (param f64)))',
        '  (import "env" "__poly_print_newline" (func $__poly_print_newline))',
    ]


_ALLOCATOR = """
  (func $__poly_alloc (export "polyglot_alloc") (param $n i32) (result i32)
    (local $size i32)
    (local $prev i32)
    (local $cur i32)
    (local $top i32)
    (local $need i32)
    (local $bytes i32)
    (local $pages i32)
    (local.set $size
      (i32.add
        (i32.and (i32.add (local.get $n) (i32.const 7)) (i32.const -8))
        (i32.const 16)))
    (local.set $cur (global.get $__free))
    (block $done
      (loop $scan
        (br_if $done (i32.eqz (local.get $cur)))
        (if (i32.ge_u (i32.load (local.get $cur)) (local.get $size))
          (then
            (if (i32.eqz (local.get $prev))
              (then (global.set $__free (i32.load offset=4 (local.get $cur))))
              (else
                (i32.store offset=4 (local.get $prev)
                  (i32.load offset=4 (local.get $cur)))))
            (return (i32.add (local.get $cur) (i32.const 16)))))
        (local.set $prev (local.get $cur))
        (local.set $cur (i32.load offset=4 (local.get $cur)))
        (br $scan)))
    (local.set $top (global.get $__heap))
    (local.set $need (i32.add (local.get $top) (local.get $size)))
    (local.set $bytes (i32.mul (memory.size) (i32.const 65536)))
    (if (i32.gt_u (local.get $need) (local.get $bytes))
      (then
        (local.set $pages
          (i32.div_u
            (i32.add
              (i32.sub (local.get $need) (local.get $bytes))
              (i32.const 65535))
            (i32.const 65536)))
        (if (i32.eq (memory.grow (local.get $pages)) (i32.const -1))
          (then (unreachable)))))
    (i32.store (local.get $top) (local.get $size))
    (i32.store offset=4 (local.get $top) (i32.const 0))
    (global.set $__heap (local.get $need))
    (i32.add (local.get $top) (i32.const 16)))

  (func $__poly_free (export "polyglot_free") (param $p i32)
    (local $header i32)
    (if (i32.eqz (local.get $p)) (then (return)))
    (local.set $header (i32.sub (local.get $p) (i32.const 16)))
    (i32.store offset=4 (local.get $header) (global.get $__free))
    (global.set $__free (local.get $header)))

  (func $__poly_reset (export "polyglot_reset")
    (global.set $__heap (global.get $__heap_base))
    (global.set $__free (i32.const 0)))
"""

_STRINGS = """
  (func $__str_len (param $p i32) (result i32)
    (i32.load (local.get $p)))

  (func $__str_eq (param $a i32) (param $b i32) (result i32)
    (local $len i32)
    (local $i i32)
    (local.set $len (i32.load (local.get $a)))
    (if (i32.ne (local.get $len) (i32.load (local.get $b)))
      (then (return (i32.const 0))))
    (block $same
      (loop $cmp
        (br_if $same (i32.ge_u (local.get $i) (local.get $len)))
        (if (i32.ne
              (i32.load8_u offset=4 (i32.add (local.get $a) (local.get $i)))
              (i32.load8_u offset=4 (i32.add (local.get $b) (local.get $i))))
          (then (return (i32.const 0))))
        (local.set $i (i32.add (local.get $i) (i32.const 1)))
        (br $cmp)))
    (i32.const 1))

  (func $__str_concat (param $a i32) (param $b i32) (result i32)
    (local $left i32)
    (local $right i32)
    (local $total i32)
    (local $out i32)
    (local.set $left (i32.load (local.get $a)))
    (local.set $right (i32.load (local.get $b)))
    (local.set $total (i32.add (local.get $left) (local.get $right)))
    (local.set $out
      (call $__poly_alloc (i32.add (local.get $total) (i32.const 5))))
    (i32.store (local.get $out) (local.get $total))
    (memory.copy
      (i32.add (local.get $out) (i32.const 4))
      (i32.add (local.get $a) (i32.const 4))
      (local.get $left))
    (memory.copy
      (i32.add (i32.add (local.get $out) (i32.const 4)) (local.get $left))
      (i32.add (local.get $b) (i32.const 4))
      (local.get $right))
    (i32.store8
      (i32.add (i32.add (local.get $out) (i32.const 4)) (local.get $total))
      (i32.const 0))
    (local.get $out))
"""


def render_runtime(heap_base: int, pages: int) -> list[str]:
    """Memory declaration, heap globals and the helper functions."""
    lines = [
        f'  (memory (export "memory") {pages})',
        f"  (global $__heap_base i32 (i32.const {heap_base}))",
        f"  (global $__heap (mut i32) (i32.const {heap_base}))",
        "  (global $__free (mut i32) (i32.const 0))",
    ]
    lines.extend(_ALLOCATOR.strip("\n").splitlines())
    lines.extend(_STRINGS.strip("\n").splitlines())
    return lines
