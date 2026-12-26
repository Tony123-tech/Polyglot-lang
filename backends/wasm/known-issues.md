# WASM backend: known issues

- Compute island only: no filesystem, sockets, clock, randomness or processes.
- Unsupported host constructs produce E013 instead of a compile crash.
