# `std:gui` — a GUI stack written from scratch

`std:gui` is opt-in: `include!("std:gui");`. It does not wrap Qt, GTK, SDL,
Cocoa, Tk or a browser. The library owns these layers:

1. **Raster** — `Color`, `Rect` and `Image`. Every pixel is an `i64` in an
   ARGB layout; rectangles, lines, circles, triangles, convex polygons,
   `blit`, a single-rectangle clip, alpha compositing and four blend modes are
   implemented here. Linear, bilinear and radial gradients are raster
   operations, not shaders.
2. **Text** — an embedded public-domain 8x8 bitmap font
   ([`font8x8_basic`](https://github.com/dhepper/font8x8), Daniel Hepper,
   public domain, based on Marcel Sondaar / IBM public-domain VGA fonts), plus
   external fixed-cell `.fnt`, XBM-atlas and BDF bitmap loaders. `draw_text`
   draws glyph pixels itself; there is no system font lookup. The embedded
   face remains the default and the fallback for a missing external glyph.
3. **Widget tree** — `Node` and `App`: flat panels, labels, buttons and
   single-line text boxes, column/grid layout, alignment, reversed-order hit
   testing, hover/pressed/focus state, Tab/Enter routing, text editing and
   whole-node dragging.
4. **Time and animation** — `Tween`, `RectTween`, `ColorTween`, easing curves
   and an `App` frame clock. The presenter or caller supplies monotonic
   milliseconds; the library does not create a thread.
5. **Layout helpers** — `Rect::pad`, `Rect::intersection`,
   `Rect::align_in`, `App::grid` and `App::align`.

![The example window, rendered by std:gui](../examples/gui/hello.png)

![The X11 presenter showing the windowed example](../examples/gui/window.png)

![The form example: text box, drag card, grid and tweened buttons](../examples/gui/form.png)

![A 5x7 external font loaded from examples/gui/fonts/tiny.fnt](../examples/gui/font.png)

The raster capture comes from `examples/gui/hello.poly`; the form capture comes
from `examples/gui/form.poly`; the external-font capture comes from
`examples/gui/font_demo.poly`. The only external tool used to turn the library's
PPM into a PNG for this page was ImageMagick.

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
- `key` takes platform-independent codes: `9` Tab, `13` Enter, `32` Space,
  `8` Backspace, and printable ASCII `32..=126`.
- Tab walks enabled buttons and text boxes, wrapping at the end. Enter/Space
  fire a focused button. A focused text box consumes Backspace and printable
  keys, fires its submit callback on Enter, and passes Tab to the next widget.
- `focus` is public so a presenter can restore focus after a window regains it.
- A callback has the type `fn(i64) -> ()` and receives the node id. Pass a
  top-level function; closures are not stored in a node in this version.
- `set_draggable(id, true)` makes any node draggable. A pointer move beyond
  3 px sets `drag_moved`; `on_drag(id)` fires on every move, and release does
  not also fire the click. `dragging()` returns the active node id or `-1`.

Hit testing walks the node list in reverse, so the last added node wins. Panels
are background nodes and are never clickable unless made draggable. A disabled
button remains visible but is skipped by pointer and keyboard activation.

## Text boxes

`App::textbox(placeholder, on_change)` creates a 240x36 single-line box with a
64-character default limit. The callback receives only the node id, so read the
current value with `text_of(id)`. `set_on_submit(id, callback)` installs the
Enter callback; `set_max_len`, `set_placeholder`, `set_text_value`,
`insert_char` and `backspace` are public. The box is ASCII-only: `insert_char`
accepts codes 32–126, `set_text_value` drops every byte outside that range, and
`backspace` removes one byte. A byte is therefore a character, so `len()`,
`max_len` and the caret position cannot disagree. The caret is drawn at
`node.cursor` — the field is public, so a caller that moves it gets a caret that
moves with it — and blinks every 500 ms using the app clock. There is no
selection, keyboard caret motion, clipboard or IME.

## External bitmap fonts

The built-in 8x8 face is always available through `Font::embedded()` and is
what `App::new` installs. Three loaders read font data through `std:fs` and
return a `Font`; none of them asks the host for a font:

- `load_fnt_font(path)` — fixed-cell text format, extension `.fnt` (`.raw` is
  accepted as an alias by `load_font`).
- `load_xbm_font(map_path, atlas_path)` — an XBM bitmap atlas plus a text map.
- `load_bdf_font(path)` — a BDF 2.1 bitmap font.
- `load_font(path)` — dispatches `.bdf` to BDF and everything else to the
  fixed-cell reader.

A `Font` is public data: `name`, `width`, `height` and `glyphs`. Each
`FontGlyph` carries `code`, `width`, `height`, `advance`, `stride` and
row bit masks. `Font::text_width`, `Font::text_height` and
`Font::draw_text(&mut image, x, y, text, color, scale)` use the glyph advance
and height, so proportional bitmap fonts keep correct spacing. A code with no
glyph falls back to `?`; if the font has no `?`, that code draws nothing.
Bytes, not Unicode scalar values, are looked up.

A font whose glyph rows are too wide is refused, not trimmed: one row is packed
into an `i64`, so a width of 57 or more pads the stride to 64 and the leftmost
pixel would land on bit 63. `load_fnt_font`, `load_xbm_font` and
`load_bdf_font` all reject a width above 56 with a message that says so; BDF
refuses the glyph rather than silently dropping it.

`App::set_font(font)` switches every label, button, text box and titlebar
caption; `get_font()` returns a clone of the current font. The titlebar stays
34 px high even if the external face is taller than 8 px, so keep a custom
title font small or accept clipping. A font swaps the default face; it does not
add shaping, kerning or a second fallback chain.

### Fixed-cell `.fnt`

The first non-comment line is the header:

```text
gui-fnt 5 7 65 3 6
```

That is width, height, first code, glyph count and advance in pixels. Each
glyph follows as `height` hexadecimal rows, left-aligned in `ceil(width/8)`
bytes. Blank lines and `#` comments are skipped. The shipped fixture is
[`examples/gui/fonts/tiny.fnt`](../examples/gui/fonts/tiny.fnt).

### XBM atlas

The map is a sidecar text file:

```text
cell=8 8
first=65
count=2
grid=2
advance=8
```

`cell` is the glyph cell, `first` is the first code, `count` is the number of
cells, `grid` is the number of columns, and `advance` defaults to `cell + 1`.
The atlas is a normal XBM `#define ..._width`, `#define ..._height`,
`static unsigned char ..._bits[]` file. Cells are read left-to-right,
top-to-bottom; set bits become pixels. See
[`tiny.xbm`](../examples/gui/fonts/tiny.xbm) and
[`tiny.xbm.map`](../examples/gui/fonts/tiny.xbm.map).

### BDF

`load_bdf_font` reads `FONT`, `FONTBOUNDINGBOX`, `STARTCHAR`, `ENCODING`,
`DWIDTH`, `BBX`, `BITMAP`, `ENDCHAR` and `ENDFONT`. Each `BITMAP` row is
hexadecimal; `BBX` width and height set the glyph box, and `DWIDTH` sets the
advance. Bounding-box x/y offsets, composites, encodings above one byte and
BDF properties are not interpreted. See
[`tiny.bdf`](../examples/gui/fonts/tiny.bdf).

```polyglot
let font = match load_bdf_font("fonts/term.bdf".to_string()) {
    Ok(value) => value,
    Err(_) => Font::embedded(),
};
app.set_font(font);
```

## Layout

`column(area, gap)` stacks every node whose `flow` flag is true, in insertion
order. Labels measure `10 * scale + 6`; buttons keep their `36` px height. The
return value is the height actually used, so a caller can grow a panel around
the stack. `place(id, rect)` positions a node manually and removes it from the
flow. `bounds(id)` returns the current rectangle.

`grid(area, columns, gap, row_height)` arranges flow nodes in fixed columns.
A non-positive `row_height` measures the tallest flow node in the grid, so a
label and a text box share a row cleanly. `align(id, area, horizontal,
vertical)` moves a node without resizing it and removes it from the flow;
`align_rect(area, width, height, horizontal, vertical)` is the pure geometry
form. The alignment codes are `0` start, `1` centre and `2` end.
`Rect::pad(horizontal, vertical)` shrinks a rectangle on both sides.

There is no constraint solver, wrapping, scrolling or baseline alignment in
this version. A label draws one line per `\n`; text wider than its rectangle
overflows rather than wrapping.

## Drawing beyond rectangles

`Image::set_clip(rect)` intersects every subsequent `set`, `blend`,
`fill_rect`, `blend_with` and gradient; `reset_clip()` restores the surface.
`blend_with(x, y, color, mode)` supports source-over (`0`), multiply (`1`),
additive (`2`) and screen (`3`), always compositing through the source alpha.
`stroke_circle(cx, cy, radius, thickness, color)`, `fill_triangle(a, b, c,
color)` and `fill_polygon(points, color)` are direct raster loops.
`fill_polygon` is a convex fan from the first point; a concave polygon has to
be split into triangles by the caller.
`linear_gradient(rect, start, end, vertical)`,
`linear_gradient_4(rect, tl, tr, bl, br)` and
`radial_gradient(rect, inner, outer, cx, cy, radius)` fill a rectangle.

## Animation and the frame clock

`Tween::new(start, to, duration_ms, easing)` exposes `step(delta_ms)`,
`progress()`, `eased()` and `value()` using integer `0..100` progress.
`gui_ease(kind, progress)` has linear, in-quad, out-quad, in-out-cubic and
out-cubic curves; `gui_lerp(start, to, progress)` is the integer blend.
`RectTween` and `ColorTween` are keyed by node id and are applied by
`App::animate_rect` and `App::animate_bg`.

The caller drives time with `App::advance(now_ms)`, where `now_ms` must be
monotonic milliseconds. It updates `elapsed_ms`, `delta_ms`, the frame timer and
active tweens, and returns whether a repaint is needed. `set_frame_delay(ms)`
arms a periodic repaint; `note_frame()` increments the presented-frame count and
clears the flag; `poll_timeout_ms()` is the suggested presenter wait.
`polyglot window` calls all three, so animations run in the native loop. A
headless test can call `advance(1000)`, `advance(1060)` directly.

## Lane support

| Lane | State |
| --- | --- |
| Python | ✅ `tests/test_stdlib_gui.py` executes the raster, embedded and external font loading, metrics, layout, event routing and PPM capture |
| Native | ⬜ not measured in this checkout because the VM has no `cargo`; the module uses `Vec<Node>` and `fn` fields, which the native lane lowers |
| C99 | ⛔ refused: the lane does not store a `Vec` of structs with `fn` fields |
| WASM, Zig, JIT | ⛔ not claimed |

C99 refusal is deliberate. The presenter boundary is C, not the C99 language
lane: it accepts a flat pixel buffer, so it does not need a representable
`Node`. A GUI written *inside* the C99 lane is still blocked on `Vec<Node>` and
`fn` fields.

## The platform boundary

This module is the **model**. A platform presenter is a small C shared library
under [`gui_platform/`](../gui_platform/). It owns one window and copies one
`Image` per frame; it knows nothing about panels, layouts, fonts or focus.

The ABI is in [`presenter.h`](../gui_platform/presenter.h): `polygui_open`,
`polygui_present` (packed `0x00RRGGBB` pixels), `polygui_poll` (one event),
`polygui_close`.
An event is `CLOSE`, `EXPOSE`, `RESIZE`, `MOVE`, `DOWN`, `UP` or `KEY`, with
client-area coordinates.

| Platform | Source | Window API | Status in this checkout |
| --- | --- | --- | --- |
| Linux/BSD | `presenter_x11.c` | Xlib | ✅ built and tested under Xvfb |
| Windows | `presenter_win32.c` | Win32 + GDI | ⬜ source shipped; not executed on Linux |
| macOS | `presenter_cocoa.m` | Cocoa + CoreGraphics | ⬜ source shipped; not executed on Linux |

The windowed path presents `render_content()` and lets the OS supply the frame.
`render()` keeps the drawn 34-pixel titlebar for headless captures. This is
why `examples/gui/window.png` shows only the client area.

`render()` paints a close disc in the title bar and `mouse_down` inside it sets
`App.closed`; poll it with `is_closed()`. The module never calls `exit`, so the
host decides what closing means. A host with its own window decorations calls
`request_close()` instead and may skip the builtin disc; `close_button_rect()`
returns the geometry both the painter and the hit test use.

```sh
polyglot window examples/gui/window.poly
polyglot window examples/gui/window.poly --frames 1 --capture build/window.ppm
```

`polyglot window` compiles the file on the Python lane and calls a top-level
`app() -> App`; Escape closes the window. The presenter is built on first use
with `cc` and the platform libraries. A missing compiler or display is an error,
not a silent fallback to a screenshot.

## Limits, stated plainly

- **ASCII addressing.** `draw_text` looks up bytes, so only single-byte codes
  (ASCII) are addressable. The built-in face renders a non-ASCII byte as `?`;
  an external face falls back to its own `?`, or draws nothing if it has none.
  There is no Unicode shaping, bidi or system-font fallback.
- **PPM P3 only.** `save_ppm` is a text encoder through `std:fs`. PNG/JPEG and
  binary framebuffers are not implemented; a real presenter should take the
  `Image` directly.
- **No clipping stack.** There is one explicit clip rectangle, not a
  save/restore stack; a child does not automatically clip to its parent.
- **No widgets beyond panel/label/button/text box.** No checkbox, slider, menu,
  scroll view, table or dialog.
- **Bitmap fonts only.** `.fnt`, XBM and BDF are parsed; no TrueType, OpenType,
  WOFF, color bitmap, SDF or glyph-composition format is supported.
- **BDF offsets are ignored.** `BBX` x/y offsets and `ATTRIBUTES` do not move or
  style a glyph; only the bounding-box size, bitmap rows and `DWIDTH` are used.
- **Single-line ASCII text only.** Text boxes filter to codes 32–126. No
  selection, keyboard caret motion, clipboard, IME, shaping, kerning, subpixel
  positioning or wrapping. External bitmap fonts may be proportional; their
  advances are integer pixels.
- **No background clock thread.** `advance` must be driven; `polyglot window`
  does it, a custom presenter must do the same.
- **Whole-node drag only.** No resize handles, constraints, drop targets or
  inertia.
- **Convex polygon fill only.** Concave polygons need caller-side triangles.
- **No accessibility tree, HiDPI scaling or system clipboard.**
- **No native window on macOS or Windows here.** The X11 presenter is tested;
  the Win32 and Cocoa sources are shipped but this Linux VM cannot run them.

Those limits are why the module stays opt-in and is not in `std:prelude`. A
program that does not draw a GUI should not pay for the font table.
