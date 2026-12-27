# FFI Reference

## extern blocks

```polyglot
extern "C" {
    fn puts(s: *const u8) -> i32;
}
```

## Export

```polyglot
#[no_mangle]
pub extern "C" fn add(a: i32, b: i32) -> i32 { a + b }
```
EOF