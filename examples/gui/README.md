# `std:gui` example

`hello.poly` draws the whole screen with the library: no Cocoa, X11, Qt, GTK,
SDL or browser is involved. It writes `build/gui_hello.ppm` (Netpbm P3) through
`std:fs`; `hello.png` is that capture converted with ImageMagick for the docs,
not an encoder bundled with the library.

```sh
.venv/bin/python -m api.cli run examples/gui/hello.poly
convert build/gui_hello.ppm examples/gui/hello.png   # optional preview
```

`form.poly` exercises the newer widgets and helpers: a single-line text box
with change/submit callbacks, a draggable panel, a two-column grid, a frame
timer and two colour tweens. It also writes a headless capture:

```sh
.venv/bin/python -m api.cli run examples/gui/form.poly
convert build/gui_form.ppm examples/gui/form.png   # optional preview
```

`form.png` is that capture. `window.poly` is the interactive path. It defines `app() -> App`; the X11
presenter opens a client-area window, copies `render_content()`, and forwards
pointer/key events. `Escape` closes it.

```sh
polyglot window examples/gui/window.poly
# One frame for a smoke test, plus a full render() capture:
polyglot window examples/gui/window.poly --frames 1 --capture build/window.ppm
```

`window.png` is a screenshot of the X11 window under Xvfb, not a library
encoder. The OS supplies the frame; the custom titlebar in `render()` is only
used by headless captures.

The module is opt-in (`include!("std:gui");`) and is not part of
`std:prelude`. It runs on the Python lane; the C99 lane refuses the widget tree
because it cannot store `Vec<Node>` with `fn` fields. The window is a C
presenter (`gui_platform/`), not a toolkit: X11 is tested; Win32 and Cocoa are
shipped source for their own operating systems. See
[docs/std-gui.md](../../docs/std-gui.md).
