# `std:gui` — a GUI stack written from scratch

`std:gui` is opt-in: `include!("std:gui");`. It does not wrap Qt, GTK, SDL,
Cocoa, Tk or a browser. The library owns three layers:

1. **Raster** — `Color`, `Rect` and `Image`. Every pixel is an `i64` in an
   ARGB layout; `fill_rect`, `stroke_rect`, `line`, `circle`, `fill_round_rect`,
   `blit` and alpha compositing are implemented here.
2. **Text** — an embedded public-domain 8x8 bitmap font
   ([`font8x8_basic`](https://github.com/dhepper/font8x8), Daniel Hepper,
   public domain, based on Marcel Sondaar / IBM public-domain VGA fonts).
   `draw_text` draws glyph pixels itself; there is no system font lookup.
3. **Widget tree** — `Node` and `App`: flat panels, labels and buttons, a
   `column` layout, reversed-order hit testing, hover/pressed/focus state,
   Tab/Enter routing and painting.

![The example window, rendered by std:gui](../examples/gui/hello.png)

The capture above comes from `examples/gui/hello.poly`; the only external tool
used to turn the library's PPM into a PNG for this page was ImageMagick.

## One screen

```polyglot
include!("std:gui");

fn clicked(id: i64) {
    println!("clicked {}", id);
}

fn main() -> i64 {
    let mut app = App::new("Hello".to_string(), 360, 220);
    app.panel(Rect::new(12, 12, 336, 120), Color::hex(0xffffff));
    let title = app.label("Drawn by our raster".to_string(), Color::hex(0x20242c), 2);
    app.place(title, Rect::new(28, 28, 300, 20));
    let button = app.button("Click me".to_string(), clicked);
    app.place(button, Rect::new(28, 72, 160, 36));

    app.mouse_move(100, 90);
    app.mouse_down(100, 90);
    app.mouse_up(100, 90);

    match app.save_ppm("build/hello.ppm".to_string()) {
        Ok(_) => 0,
        Err(_) => 1,
    }
}
```

`App::new` sizes the outer window. The titlebar is 34 px; `content_rect()` is
the area below it. Node rectangles are in content coordinates. `render()`
returns the whole window, titlebar included; `render_content()` returns only
the body. `save_ppm` writes a Netpbm P3 file through `std:fs`.

## Coordinates and events

- Origin is top-left; `x` grows right and `y` grows down, as in the raster.
- `Rect::contains` is half-open: `x <= px < x + w`, `y <= py < y + h`.
- `mouse_move`, `mouse_down` and `mouse_up` take content coordinates. A click
  fires only when press and release land on the same enabled button.
- `key` takes platform-independent codes: `9` Tab, `13` Enter, `32` Space.
  Tab walks enabled buttons and wraps; Enter/Space fires the focused button.
- `focus` is public so a presenter can restore focus after a window regains it.
- A callback has the type `fn(i64) -> ()` and receives the node id. Pass a
  top-level function; closures are not stored in a node in this version.

Hit testing walks the node list in reverse, so the last added node wins. Panels
are background nodes and are never clickable. A disabled button remains visible
but is skipped by pointer and keyboard activation.

## Layout

`column(area, gap)` stacks every node whose `flow` flag is true, in insertion
order. Labels measure `10 * scale + 6`; buttons keep their `36` px height. The
return value is the height actually used, so a caller can grow a panel around
the stack. `place(id, rect)` positions a node manually and removes it from the
flow. `bounds(id)` returns the current rectangle.

There is no constraint solver, wrapping, scrolling or baseline alignment in
this version. A label draws one line per `\n`; text wider than its rectangle
overflows rather than wrapping.

## Lane support

| Lane | State |
| --- | --- |
| Python | ✅ `tests/test_stdlib_gui.py` executes the raster, font metrics, layout, event routing and PPM capture |
| Native | ⬜ not measured in this checkout because the VM has no `cargo`; the module uses `Vec<Node>` and `fn` fields, which the native lane lowers |
| C99 | ⛔ refused: the lane does not store a `Vec` of structs with `fn` fields |
| WASM, Zig, JIT | ⛔ not claimed |

C99 refusal is deliberate. A future C99 presenter can take the `Image` as a
flat `Vec<i64>` and paint it, but the widget tree itself stays on the Python or
native lane until the C99 lane has a representable `Node`.

## The platform boundary

This module is the **model**, not the window. A platform presenter has one job:

1. create a window of `App.width` by `App.height`;
2. upload the pixels of `render()` (or `render_content()` plus its own chrome);
3. translate native mouse/key events into `mouse_move` / `mouse_down` /
   `mouse_up` / `key` calls;
4. request a new frame after any event that changes state.

That contract is intentionally smaller than a toolkit. A future backend can
use Cocoa + CoreGraphics, XCB or Win32 GDI without changing a widget, a layout
rule or a test in this library. The current checkout ships the model and the
headless PPM capture only; opening a real window is open work.

## Limits, stated plainly

- **ASCII only.** A non-ASCII byte has no glyph and renders as `?`. There is no
  shaping, kerning or fallback font.
- **PPM P3 only.** `save_ppm` is a text encoder through `std:fs`. PNG/JPEG and
  binary framebuffers are not implemented; a real presenter should take the
  `Image` directly.
- **No clipping stack.** Clipping is against the surface bounds only. A child
  does not clip to its parent.
- **No widgets beyond panel/label/button.** No text input, checkbox, slider,
  menu, scroll view or dialog.
- **No animation loop or clock.** The caller decides when to render.
- **No accessibility tree, IME, HiDPI scaling or clipboard.**
- **No native window.** See “The platform boundary”.

Those limits are why the module stays opt-in and is not in `std:prelude`. A
program that does not draw a GUI should not pay for the font table.
