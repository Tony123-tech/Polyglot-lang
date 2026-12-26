# std:gui

std:gui — a small GUI stack built from scratch.

The stack has three parts:

* `Color`, `Rect` and `Image` are a software raster surface. No window
system, no graphics library and no host toolkit is involved.
* a public-domain 8x8 bitmap font is embedded below, so text is pixels the
library draws itself.
* `Node` and `App` are a flat widget tree: layout, hit testing, focus,
mouse/key routing and painting.

A platform presenter is a separate host library under `gui_platform/`.
`Image` is the boundary: a Cocoa, X11 or Win32 presenter only has to put
those pixels on screen and feed events back through `App`; `polyglot window`
drives that contract. The module itself runs on the Python and native lanes;
C99 is refused because this module stores `Vec<Node>` and uses `fn` values,
which the C99 lane does not lower.

## Public API

- `Color` (struct)
- `Rect` (struct)
- `Point` (struct)
- `Image` (struct)
- `Tween` (struct)
- `gui_ease` (fn)
- `gui_lerp` (fn)
- `RectTween` (struct)
- `ColorTween` (struct)
- `Glyph` (struct)
- `FontGlyph` (struct)
- `Font` (struct)
- `load_fnt_font` (fn)
- `load_xbm_font` (fn)
- `XbmImage` (struct)
- `load_bdf_font` (fn)
- `load_font` (fn)
- `Node` (struct)
- `App` (struct)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
