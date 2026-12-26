# Comparison with other languages

| Aspect | Polyglot | Rust | Go | Python |
| --- | --- | --- | --- | --- |
| Explicit integer widths | yes | yes | platform ints | no |
| Borrow checking | yes (E009) | yes | no | no |
| Multiple backends | python, native, C99, Zig, WASM, JIT | native | native | native |
| Fast reference lane | yes (Python) | no | no | yes |
| Stable error codes | E001-E019 | compiler codes | partial | no |

Polyglot focuses on education and parity: one front end, several lanes, and a
small, documented diagnostic surface.
