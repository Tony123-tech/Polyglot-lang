"""`std:gui` — the from-scratch raster, font and widget stack."""

from __future__ import annotations

from pathlib import Path

from backends import get_backend
from compiler.core.include_expander import load_program


def _run(tmp_path: Path, source: str) -> dict:
    path = tmp_path / "gui_probe.poly"
    path.write_text(source, encoding="utf-8")
    namespace = get_backend("python", trusted=True).compile(load_program(str(path)))
    return namespace


RASTER = """\
include!("std:gui");

fn main() -> i64 {
    let mut image = Image::new(8, 6, Color::hex(0x000000));
    // A rectangle that starts outside the surface is clipped, not refused.
    image.fill_rect(Rect::new(-2, -1, 4, 3), Color::hex(0xff0000));
    image.set(20, 20, Color::hex(0xffffff));
    let a = image.get(0, 0);
    let b = image.get(1, 1);
    let c = image.get(2, 2);
    println!("{} {} {}", a.r, a.g, a.b);
    println!("{} {} {}", b.r, b.g, b.b);
    println!("{} {} {}", c.r, c.g, c.b);

    // Source-over: black at 50% over white lands on 127, not 128.
    image.fill_rect(Rect::new(2, 2, 2, 2), Color::hex(0xffffff));
    image.blend(2, 2, Color::rgba(0, 0, 0, 128));
    let d = image.get(2, 2);
    println!("{} {} {}", d.r, d.g, d.b);

    image.line(0, 5, 7, 5, Color::hex(0x00ff00));
    let e = image.get(7, 5);
    println!("{} {} {}", e.r, e.g, e.b);
    image.pixel_count()
}
"""


def test_raster_clips_and_blends(tmp_path: Path, capsys) -> None:
    namespace = _run(tmp_path, RASTER)
    assert namespace["main"]() == 48
    assert capsys.readouterr().out.split("\n")[:5] == [
        "255 0 0",
        "255 0 0",
        "0 0 0",
        "127 127 127",
        "0 255 0",
    ]


TEXT = """\
include!("std:gui");

fn lit(image: Image) -> i64 {
    let mut count = 0;
    let mut y = 0;
    while y < image.height {
        let mut x = 0;
        while x < image.width {
            let c = image.get(x, y);
            if c.r > 0 { count = count + 1; }
            x = x + 1;
        }
        y = y + 1;
    }
    count
}

fn main() -> i64 {
    let mut image = Image::new(12, 10, Color::hex(0x000000));
    image.draw_text(0, 0, "A".to_string(), Color::hex(0xffffff), 1);
    println!("{}", lit(image));
    println!("{} {}", Image::text_width("AB".to_string(), 1), Image::text_width("AB".to_string(), 2));
    println!("{}", Image::text_height("A\\nB".to_string(), 1));
    // A non-ASCII byte has no glyph; it falls back to '?' instead of guessing.
    let mut wide = Image::new(8, 8, Color::hex(0x000000));
    wide.draw_text(0, 0, "é".to_string(), Color::hex(0xffffff), 1);
    lit(wide)
}
"""


def test_text_uses_the_embedded_bitmap_font(tmp_path: Path, capsys) -> None:
    namespace = _run(tmp_path, TEXT)
    result = namespace["main"]()
    lines = capsys.readouterr().out.split("\n")
    # The shipped 8x8 'A' has 28 set pixels; the table is data, not a host font.
    assert lines[0] == "28"
    assert lines[1] == "17 34"
    assert lines[2] == "18"
    assert result > 0


LAYOUT = """\
include!("std:gui");

fn main() -> i64 {
    let mut app = App::new("layout".to_string(), 220, 160);
    let first = app.label("First".to_string(), Color::hex(0x000000), 2);
    let button = app.button("Go".to_string(), gui_probe_noop);
    let area = app.content_rect().inset(12);
    let used = app.column(area, 8);
    let a = match app.bounds(first) { Some(v) => v, None => Rect::new(0, 0, 0, 0) };
    let b = match app.bounds(button) { Some(v) => v, None => Rect::new(0, 0, 0, 0) };
    println!("{} {} {} {}", a.x, a.y, a.w, a.h);
    println!("{} {} {} {}", b.x, b.y, b.w, b.h);
    println!("{} {}", used, app.content_rect().h);
    used
}

fn gui_probe_noop(_id: i64) {}
"""


def test_column_layout_uses_the_content_rect(tmp_path: Path, capsys) -> None:
    namespace = _run(tmp_path, LAYOUT)
    assert namespace["main"]() == 70
    lines = capsys.readouterr().out.split("\n")
    assert lines[0] == "12 12 196 26"
    assert lines[1] == "12 46 196 36"
    assert lines[2] == "70 126"


EVENTS = """\
include!("std:gui");

static mut CLICKS: i64 = 0;

fn clicked(id: i64) {
    CLICKS = CLICKS + 1;
    println!("click {}", id);
}

fn main() -> i64 {
    let mut app = App::new("events".to_string(), 240, 160);
    let one = app.button("One".to_string(), clicked);
    let two = app.button("Two".to_string(), clicked);
    app.column(app.content_rect().inset(12), 8);
    let a = match app.bounds(one) { Some(v) => v, None => Rect::new(0, 0, 0, 0) };
    let b = match app.bounds(two) { Some(v) => v, None => Rect::new(0, 0, 0, 0) };

    // A click press and release inside the same button fires once.
    let ax = a.x + a.w / 2;
    let ay = a.y + a.h / 2;
    app.mouse_move(ax, ay);
    app.mouse_down(ax, ay);
    app.mouse_up(ax, ay);

    // A drag that ends outside does not fire.
    app.mouse_down(ax, ay);
    app.mouse_move(0, 0);
    app.mouse_up(0, 0);

    // Tab moves focus from the first to the second; Enter activates it.
    app.key(9);
    app.key(13);
    println!("hover {} focus {} pressed {}", app.hovered, app.focused, app.pressed);

    // A disabled button ignores pointer activation.
    app.set_enabled(one, false);
    app.mouse_down(ax, ay);
    app.mouse_up(ax, ay);
    CLICKS
}
"""


def test_mouse_focus_and_keyboard_dispatch(tmp_path: Path, capsys) -> None:
    namespace = _run(tmp_path, EVENTS)
    assert namespace["main"]() == 2
    out = capsys.readouterr().out
    # One pointer click on button 0 and one Enter on button 1.
    assert out.count("click 0") == 1
    assert out.count("click 1") == 1


PPM = """\
include!("std:gui");

fn main() -> i64 {
    let mut app = App::new("capture".to_string(), 96, 64);
    app.label("Hi".to_string(), Color::hex(0x000000), 2);
    app.button("OK".to_string(), gui_probe_noop);
    app.column(app.content_rect().inset(8), 6);
    let image = app.render();
    println!("{} {} {}", image.width, image.height, image.pixel_count());
    match image.save_ppm("__PPM__".to_string()) {
        Ok(_) => 1,
        Err(_) => 0,
    }
}

fn gui_probe_noop(_id: i64) {}
"""


def test_render_writes_a_netpbm_capture(tmp_path: Path, capsys) -> None:
    ppm = tmp_path / "capture.ppm"
    namespace = _run(tmp_path, PPM.replace("__PPM__", str(ppm)))
    assert namespace["main"]() == 1
    assert capsys.readouterr().out.strip() == "96 64 6144"
    tokens = ppm.read_text(encoding="ascii").split()
    assert tokens[:4] == ["P3", "96", "64", "255"]
    assert len(tokens) == 4 + 96 * 64 * 3


ROUNDING = """\
include!("std:gui");

fn main() -> i64 {
    let mut image = Image::new(16, 16, Color::hex(0xffffff));
    image.fill_round_rect(Rect::new(0, 0, 16, 16), 6, Color::hex(0xff0000));
    let corner = image.get(0, 0);
    let edge = image.get(8, 0);
    let centre = image.get(8, 8);
    println!("{} {} {}", corner.g, edge.g, centre.g);
    let mut shadow = Image::new(4, 4, Color::hex(0xffffff));
    shadow.fill_rect(Rect::new(0, 0, 4, 4), Color::hex(0x000000).with_alpha(64));
    let half = shadow.get(0, 0);
    println!("{}", half.r);
    (corner.r + edge.r + centre.r + half.r) as i64
}
"""


def test_round_rect_keeps_corners_and_alpha_composites(tmp_path: Path, capsys) -> None:
    namespace = _run(tmp_path, ROUNDING)
    result = namespace["main"]()
    assert capsys.readouterr().out.strip().split("\n") == ["255 0 0", "191"]
    assert result == 956
