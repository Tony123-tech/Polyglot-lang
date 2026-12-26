# Host seams

Host seams are compiler-reserved names that connect pure `.poly` stdlib code
to the host lane.

| Seam | Python | Native Rust | C99 | Zig | WASM |
| --- | --- | --- | --- | --- | --- |
| `__time_now_ms`, `__time_now_ns` | yes | yes | no | no | no |
| `__time_monotonic_ms`, `__time_monotonic_ns` | yes | yes | no | no | no |
| `__time_sleep_ms` | yes | yes | no | no | no |
| `__fs_read_text`, `__fs_write_text`, `__fs_*` | yes | yes | partial | partial | no |
| `__http_send` | yes | stub | no | no | no |
| `__tcp_exchange` | yes | stub | no | no | no |

Unsupported lanes refuse the construct with `E003` (or `E013` on WASM).
