# ABI Reference

## Calling convention

- C ABI for FFI exports.
- `#[no_mangle]` exports use C names.

## Layout

- `#[repr(C)]` structs follow C layout.
- Alignment via `#[repr(align(N))]`.
EOF