# Platform presenters for `std:gui`

`std:gui` owns the model: raster, font, widget tree, hit testing and focus.
This directory owns only the window. Each backend implements the ABI in
[`presenter.h`](presenter.h), takes one packed `0xAARRGGBB` frame at a time and
returns client-area events. No Qt, GTK, SDL, Tk or browser is involved.

| File | Host | Build |
| --- | --- | --- |
| `presenter_x11.c` | Linux/BSD | `cc -O2 -fPIC -shared presenter_x11.c -o libpolygui_presenter.so -lX11` |
| `presenter_win32.c` | Windows | `cc -O2 -shared presenter_win32.c -o polygui_presenter.dll -luser32 -lgdi32` |
| `presenter_cocoa.m` | macOS | `cc -O2 -fPIC -dynamiclib -fobjc-arc presenter_cocoa.m -o libpolygui_presenter.dylib -framework Cocoa -framework CoreGraphics` |

The C ABI is `polygui_open`, `polygui_present`, `polygui_poll`,
`polygui_native_handle`, `polygui_close` and `polygui_last_error`:

- `polygui_open(title, width, height)` creates a normal OS window.
- `polygui_present(presenter, pixels, width, height)` copies a frame.
- `polygui_poll(presenter, event, timeout_ms)` returns `CLOSE`, `EXPOSE`,
  `RESIZE`, `MOVE`, `DOWN`, `UP` or `KEY`.
- Coordinates are client-area pixels with the origin at the top-left.

The window presents `render_content()`, not `render()`: the OS supplies the
frame, while `render()` includes the library's 34-pixel titlebar for headless
captures.

`runtime/gui_presenter.py` builds the right library on first use and loads it
with `ctypes`; `polyglot window file.poly` calls a top-level `app() -> App` and
drives the loop. X11 is tested under Xvfb by `tests/test_gui_presenter.py`.
Win32 and Cocoa are shipped source, not executed on this Linux VM; a platform
claim needs a build and a window on that OS.
