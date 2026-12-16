# `std:gui` example

`hello.poly` draws the whole screen with the library: no Cocoa, X11, Qt, GTK,
SDL or browser is involved. It writes `build/gui_hello.ppm` (Netpbm P3) through
`std:fs`; `hello.png` is that capture converted with ImageMagick for the docs,
not an encoder bundled with the library.

```sh
.venv/bin/python -m api.cli run examples/gui/hello.poly
convert build/gui_hello.ppm examples/gui/hello.png   # optional preview
```

The module is opt-in (`include!("std:gui");`) and is not part of
`std:prelude`. It runs on the Python lane; the C99 lane refuses the widget tree
because it cannot store `Vec<Node>` with `fn` fields. See
[docs/std-gui.md](../../docs/std-gui.md).
