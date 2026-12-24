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


DRAWING = """\
include!("std:gui");

fn main() -> i64 {
    let mut image = Image::new(8, 8, Color::rgb(255, 255, 255));
    // A clip is intersected with every draw; it is not just metadata.
    image.set_clip(Rect::new(2, 2, 4, 4));
    image.fill_rect(Rect::new(0, 0, 8, 8), Color::rgb(255, 0, 0));
    println!("{} {}", image.get(0, 0).g, image.get(3, 3).g);
    image.reset_clip();

    // All blend modes composite the result through the source alpha.
    image.fill_rect(Rect::new(0, 0, 8, 8), Color::rgb(100, 100, 100));
    image.blend_with(0, 0, Color::rgb(50, 20, 10), 1);
    image.blend_with(1, 1, Color::rgb(50, 20, 10), 2);
    image.blend_with(2, 2, Color::rgb(50, 20, 10), 3);
    println!("{} {} {}", image.get(0, 0).r, image.get(1, 1).r, image.get(2, 2).r);

    image.stroke_circle(4, 4, 3, 1, Color::rgb(255, 0, 0));
    println!("{}", image.get(4, 1).r);

    image.fill_triangle(Point::new(0, 0), Point::new(4, 0), Point::new(0, 4), Color::rgb(0, 255, 0));
    println!("{} {}", image.get(1, 1).g, image.get(3, 3).g);

    let mut points = [].to_vec();
    points.push(Point::new(0, 0));
    points.push(Point::new(4, 0));
    points.push(Point::new(4, 4));
    points.push(Point::new(0, 4));
    image.fill_polygon(points, Color::rgb(0, 0, 255));
    println!("{}", image.get(1, 1).b);

    image.linear_gradient(Rect::new(0, 0, 8, 8), Color::rgb(255, 0, 0), Color::rgb(0, 0, 255), false);
    let left = image.get(0, 1);
    let right = image.get(7, 1);
    println!("{} {} {} {}", left.r, left.b, right.r, right.b);

    // A radial gradient is quadratic in distance: centre white, corner black.
    image.radial_gradient(Rect::new(0, 0, 8, 8), Color::rgb(255, 255, 255), Color::rgb(0, 0, 0), 4, 4, 4);
    println!("{} {}", image.get(4, 4).r, image.get(0, 0).r);

    let mut corners = Image::new(2, 2, Color::rgb(0, 0, 0));
    corners.linear_gradient_4(
        Rect::new(0, 0, 2, 2),
        Color::rgb(255, 0, 0),
        Color::rgb(0, 255, 0),
        Color::rgb(0, 0, 255),
        Color::rgb(255, 255, 255),
    );
    println!(
        "{} {} {} {} {} {} {} {}",
        corners.get(0, 0).r, corners.get(0, 0).g,
        corners.get(1, 0).g, corners.get(1, 0).b,
        corners.get(0, 1).r, corners.get(0, 1).b,
        corners.get(1, 1).r, corners.get(1, 1).g
    );
    0
}
"""


def test_drawing_clip_blend_primitives_and_gradients(tmp_path: Path, capsys) -> None:
    namespace = _run(tmp_path, DRAWING)
    assert namespace["main"]() == 0
    assert capsys.readouterr().out.strip().split("\n") == [
        "255 0",
        "19 150 131",
        "255",
        "255 100",
        "255",
        "255 0 0 255",
        "255 0",
        "255 0 255 0 0 255 255 255",
    ]


INTERACTION = """\
include!("std:gui");

static mut CHANGES: i64 = 0;
static mut SUBMITS: i64 = 0;
static mut CLICKS: i64 = 0;
static mut DRAGS: i64 = 0;

fn changed(_id: i64) { CHANGES = CHANGES + 1; }
fn submitted(_id: i64) { SUBMITS = SUBMITS + 1; }
fn clicked(_id: i64) { CLICKS = CLICKS + 1; }
fn dragged(_id: i64) { DRAGS = DRAGS + 1; }

fn rect_of(app: &App, id: i64) -> Rect {
    match app.bounds(id) { Some(v) => v, None => Rect::new(0, 0, 0, 0) }
}

fn main() -> i64 {
    let mut app = App::new("interaction".to_string(), 400, 300);
    let name = app.textbox("type".to_string(), changed);
    let go = app.button("Go".to_string(), clicked);
    app.column(app.content_rect().inset(10), 8);

    // A press and release on the button fires one click; a real drag moves
    // the node, reports it once and suppresses the click.
    let r = rect_of(&app, go);
    app.mouse_down(r.x + 10, r.y + 10);
    app.mouse_up(r.x + 10, r.y + 10);
    app.set_draggable(go, true);
    app.set_on_drag(go, dragged);
    app.mouse_down(r.x + 10, r.y + 10);
    app.mouse_move(r.x + 80, r.y + 40);
    app.mouse_up(r.x + 80, r.y + 40);
    let moved = rect_of(&app, go);
    println!("click={} drag={} {} {}", CLICKS, DRAGS, moved.x, moved.y);

    // Clicking a text box focuses it but must not fire the submit callback;
    // only Enter does that.
    let nr = rect_of(&app, name);
    app.set_on_submit(name, submitted);
    app.focus(name);
    app.mouse_down(nr.x + 20, nr.y + 10);
    app.mouse_up(nr.x + 20, nr.y + 10);
    println!("box_click={}", SUBMITS);
    app.set_max_len(name, 4);
    app.key(65);
    app.key(66);
    app.key(8);
    app.key(32);
    app.key(67);
    println!("text={} changes={}", app.text_of(name), CHANGES);
    let d = app.insert_char(name, 68);
    let e = app.insert_char(name, 69);
    println!("full={} {} {} changes={}", d, e, app.text_of(name), CHANGES);
    app.key(13);
    println!("submit={}", SUBMITS);

    // Tab cycles focus from the box to the next focusable widget.
    app.focus(name);
    app.key(9);
    println!("focus_button={}", app.focused == go);
    app.key(13);
    println!("clicks={}", CLICKS);
    CLICKS + SUBMITS + DRAGS + CHANGES
}
"""


def test_textbox_drag_and_keyboard_dispatch(tmp_path: Path, capsys) -> None:
    namespace = _run(tmp_path, INTERACTION)
    assert namespace["main"]() == 10
    assert capsys.readouterr().out.strip().split("\n") == [
        "click=1 drag=1 80 84",
        "box_click=0",
        "text=A C changes=5",
        "full=true false A CD changes=6",
        "submit=1",
        "focus_button=true",
        "clicks=2",
    ]


ANIMATION = """\
include!("std:gui");

fn main() -> i64 {
    let mut tween = Tween::new(0, 100, 10, 0);
    let alive = tween.step(5);
    println!("{} {} {}", alive, tween.progress(), tween.value());
    let mut rect_tween = RectTween::new(1, Rect::new(0, 0, 10, 10), Rect::new(100, 100, 10, 10), 10, 0);
    rect_tween.step(5);
    let mid = rect_tween.current();
    println!("{} {} {} {} {}", mid.x, mid.y, mid.w, mid.h, rect_tween.active);

    let mut app = App::new("anim".to_string(), 400, 300);
    let button = app.button("Go".to_string(), gui_probe_noop);
    app.column(app.content_rect().inset(10), 8);
    app.set_frame_delay(16);
    app.animate_rect(button, Rect::new(200, 100, 100, 36), 100, 3);
    app.advance(1000);
    let tick = app.advance(1060);
    let before = app.frames;
    app.note_frame();
    let active = app.active_animations();
    let moved = match app.bounds(button) { Some(v) => v, None => Rect::new(0, 0, 0, 0) };
    println!("{} {} {} {} {}", tick, before, app.frames, active, moved.x);
    app.advance(1200);
    println!("{}", app.active_animations());
    0
}

fn gui_probe_noop(_id: i64) {}
"""


def test_tween_and_timer_drive_animation(tmp_path: Path, capsys) -> None:
    namespace = _run(tmp_path, ANIMATION)
    assert namespace["main"]() == 0
    assert capsys.readouterr().out.strip().split("\n") == [
        "true 50 50",
        "50 50 10 10 true",
        "true 0 1 1 131",
        "0",
    ]


GRID_LAYOUT = """\
include!("std:gui");

fn changed(_id: i64) {}

fn rect_of(app: &App, id: i64) -> Rect {
    match app.bounds(id) { Some(v) => v, None => Rect::new(0, 0, 0, 0) }
}

fn main() -> i64 {
    let mut app = App::new("layout".to_string(), 400, 300);
    let one = app.label("1".to_string(), Color::rgb(0, 0, 0), 1);
    let two = app.textbox("2".to_string(), changed);
    let three = app.label("3".to_string(), Color::rgb(0, 0, 0), 1);
    let four = app.textbox("4".to_string(), changed);
    let used = app.grid(app.content_rect().inset(10), 2, 8, 0);
    let a = rect_of(&app, one);
    let b = rect_of(&app, two);
    let c = rect_of(&app, three);
    let d = rect_of(&app, four);
    println!("{} {} {} {} {} {} {} {} {}", used, a.x, a.y, b.x, b.y, c.x, c.y, d.x, d.y);

    let aligned = app.align(four, Rect::new(0, 0, 400, 300), 1, 1);
    let e = rect_of(&app, four);
    let pure = App::align_rect(Rect::new(10, 10, 200, 100), 80, 36, 1, 1);
    println!("{} {} {} {} {}", aligned, e.x, e.y, pure.x, pure.y);
    println!("{} {} {} {}", Rect::new(0, 0, 10, 10).pad(3, 2).x, Rect::new(0, 0, 10, 10).pad(3, 2).w, Rect::new(2, 2, 8, 8).intersection(Rect::new(4, 0, 8, 8)).x, Rect::new(2, 2, 8, 8).intersection(Rect::new(4, 0, 8, 8)).w);
    0
}
"""


def test_grid_alignment_and_padding(tmp_path: Path, capsys) -> None:
    namespace = _run(tmp_path, GRID_LAYOUT)
    assert namespace["main"]() == 0
    assert capsys.readouterr().out.strip().split("\n") == [
        "80 10 10 204 10 10 54 204 54",
        "true 107 132 70 42",
        "3 4 4 6",
    ]


FONT_PROBE = """\
include!("std:gui");

fn lit(font: Font) -> i64 {
    let mut image = Image::new(20, 12, Color::hex(0x000000));
    font.draw_text(&mut image, 0, 0, "A".to_string(), Color::hex(0xffffff), 1);
    let mut count = 0;
    let mut y = 0;
    while y < image.height {
        let mut x = 0;
        while x < image.width {
            if image.get(x, y).r > 0 { count = count + 1; }
            x = x + 1;
        }
        y = y + 1;
    }
    count
}

fn main() -> i64 {
    let f = match load_fnt_font("__FNT__".to_string()) { Ok(v) => v, Err(_) => Font::embedded() };
    let x = match load_xbm_font("__XBM_MAP__".to_string(), "__XBM__".to_string()) { Ok(v) => v, Err(_) => Font::embedded() };
    let b = match load_bdf_font("__BDF__".to_string()) { Ok(v) => v, Err(_) => Font::embedded() };
    println!("{} {} {} {} {}", f.name, f.width, f.height, lit(f.clone()), f.text_width("A".to_string(), 1));
    println!("{} {} {} {} {}", x.name, x.width, x.height, lit(x.clone()), x.text_width("A".to_string(), 1));
    println!("{} {} {} {} {}", b.name, b.width, b.height, lit(b.clone()), b.text_width("A".to_string(), 1));
    let d = match load_font("__BDF__".to_string()) { Ok(v) => v, Err(_) => Font::embedded() };
    println!("dispatch {} {}", lit(d.clone()), d.text_width("A".to_string(), 1));
    0
}
"""


def test_external_font_loaders_parse_bitmap_formats(tmp_path: Path, capsys) -> None:
    root = Path("examples/gui/fonts")
    source = (
        FONT_PROBE.replace("__FNT__", str(root / "tiny.fnt"))
        .replace("__XBM_MAP__", str(root / "tiny.xbm.map"))
        .replace("__XBM__", str(root / "tiny.xbm"))
        .replace("__BDF__", str(root / "tiny.bdf"))
    )
    namespace = _run(tmp_path, source)
    assert namespace["main"]() == 0
    lines = capsys.readouterr().out.strip().split("\n")
    assert lines[0] == "fnt 5 7 13 5"
    assert lines[1] == "xbm 8 8 14 7"
    assert lines[2].split(" ")[1:] == ["8", "8", "24", "7"]
    assert lines[3] == "dispatch 24 7"


APP_FONT = """\
include!("std:gui");

fn dark(image: Image) -> i64 {
    let mut count = 0;
    let mut y = 0;
    while y < image.height {
        let mut x = 0;
        while x < image.width {
            if image.get(x, y).r == 0 { count = count + 1; }
            x = x + 1;
        }
        y = y + 1;
    }
    count
}

fn main() -> i64 {
    let mut app = App::new("font".to_string(), 40, 60);
    app.label("A".to_string(), Color::hex(0x000000), 1);
    let builtin = dark(app.render_content());
    let f = match load_fnt_font("__FNT__".to_string()) { Ok(v) => v, Err(_) => Font::embedded() };
    app.set_font(f);
    let custom = dark(app.render_content());
    println!("{} {} {}", builtin, custom, app.get_font().name);
    custom
}
"""


def test_app_can_switch_to_an_external_font(tmp_path: Path, capsys) -> None:
    root = Path("examples/gui/fonts")
    namespace = _run(tmp_path, APP_FONT.replace("__FNT__", str(root / "tiny.fnt")))
    assert namespace["main"]() == 13
    assert capsys.readouterr().out.strip() == "28 13 fnt"


GUI_FLOW = """\
include!("std:gui");

static mut CHANGES: i64 = 0;
static mut CLICKS: i64 = 0;
static mut DRAGS: i64 = 0;

fn changed(_id: i64) { CHANGES = CHANGES + 1; }
fn clicked(_id: i64) { CLICKS = CLICKS + 1; }
fn dragged(_id: i64) { DRAGS = DRAGS + 1; }

fn rect_of(app: &App, id: i64) -> Rect {
    match app.bounds(id) { Some(v) => v, None => Rect::new(0, 0, 0, 0) }
}

fn main() -> i64 {
    let mut app = App::new("flow".to_string(), 320, 240);
    let f = match load_fnt_font("__FNT__".to_string()) { Ok(v) => v, Err(_) => Font::embedded() };
    app.set_font(f);
    let entry = app.textbox("name".to_string(), changed);
    let go = app.button("Go".to_string(), clicked);
    let note = app.label("AB".to_string(), Color::hex(0xffffff), 2);
    app.column(app.content_rect().inset(10), 8);
    println!("{} {} {}", app.get_font().name, app.get_font().height, app.get_font().text_width("AB".to_string(), 1));

    let r = rect_of(&app, entry);
    app.set_draggable(entry, true);
    app.set_on_drag(entry, dragged);
    app.mouse_down(r.x + 8, r.y + 8);
    app.mouse_move(r.x + 48, r.y + 28);
    app.mouse_up(r.x + 48, r.y + 28);
    println!("{} {} {} {}", DRAGS, rect_of(&app, entry).x, rect_of(&app, entry).y, CLICKS);

    app.animate_rect(go, Rect::new(180, 120, 110, 36), 100, 2);
    app.advance(1000);
    let tick = app.advance(1060);
    println!("{} {} {}", tick, app.active_animations(), rect_of(&app, go).y);
    app.advance(1200);
    let done = rect_of(&app, go);
    println!("{} {} {} {}", done.x, done.y, done.w, done.h);

    app.focus(entry);
    app.key(65);
    app.key(66);
    let b = rect_of(&app, go);
    app.mouse_down(b.x + 12, b.y + 12);
    app.mouse_up(b.x + 12, b.y + 12);
    println!("{} {} {}", app.text_of(entry), CLICKS, CHANGES);

    let image = app.render();
    let mut light = 0;
    let mut y = 0;
    while y < image.height {
        let mut x = 0;
        while x < image.width {
            if image.get(x, y).r > 200 { light = light + 1; }
            x = x + 1;
        }
        y = y + 1;
    }
    println!("{} {} {}", image.width, image.height, light > 50000);
    println!("{}", rect_of(&app, note).y);
    CHANGES + CLICKS + DRAGS
}
"""


def test_bitmap_font_app_integration_across_layout_drag_and_tween(
    tmp_path: Path, capsys
) -> None:
    root = Path("examples/gui/fonts")
    namespace = _run(tmp_path, GUI_FLOW.replace("__FNT__", str(root / "tiny.fnt")))
    assert namespace["main"]() == 4
    assert capsys.readouterr().out.strip().split("\n") == [
        "fnt 7 11",
        "1 50 30 0",
        "true 1 109",
        "180 120 110 36",
        "AB 1 2",
        "320 240 true",
        "98",
    ]


FONT_ERRORS = """\
include!("std:gui");

fn main() -> i64 {
    let mut errors = 0;
    match load_fnt_font("__MISSING__".to_string()) { Ok(_) => { errors = errors + 0; }, Err(_) => { errors = errors + 1; } }
    match load_fnt_font("__BAD_HEADER__".to_string()) { Ok(_) => { errors = errors + 0; }, Err(_) => { errors = errors + 1; } }
    match load_bdf_font("__BAD_BDF__".to_string()) { Ok(_) => { errors = errors + 0; }, Err(_) => { errors = errors + 1; } }
    match load_font("__BAD_RAW__".to_string()) { Ok(_) => { errors = errors + 0; }, Err(_) => { errors = errors + 1; } }
    match load_xbm_font("__MISSING_XBM__".to_string(), "__MISSING_XBM__".to_string()) {
        Ok(_) => { errors = errors + 0; }, Err(_) => { errors = errors + 1; }
    }
    errors
}
"""


def test_bad_font_files_return_errors_instead_of_crashing(
    tmp_path: Path, capsys
) -> None:
    bad_header = tmp_path / "bad.fnt"
    bad_header.write_text("not-a-font\n", encoding="utf-8")
    bad_raw = tmp_path / "bad.raw"
    bad_raw.write_text("random bytes\n", encoding="utf-8")
    bad_bdf = tmp_path / "bad.bdf"
    bad_bdf.write_text("FONT bad\n", encoding="utf-8")
    source = (
        FONT_ERRORS.replace("__MISSING__", str(tmp_path / "missing.fnt"))
        .replace("__BAD_HEADER__", str(bad_header))
        .replace("__BAD_BDF__", str(bad_bdf))
        .replace("__BAD_RAW__", str(bad_raw))
        .replace("__MISSING_XBM__", str(tmp_path / "missing.xbm"))
    )
    namespace = _run(tmp_path, source)
    assert namespace["main"]() == 5
    assert capsys.readouterr().out == ""


TEXT_AND_DRAG_EDGES = """\
include!("std:gui");

static mut SUBMITS: i64 = 0;

fn submitted(_id: i64) { SUBMITS = SUBMITS + 1; }
fn changed(_id: i64) {}

fn rect_of(app: &App, id: i64) -> Rect {
    match app.bounds(id) { Some(v) => v, None => Rect::new(0, 0, 0, 0) }
}

fn main() -> i64 {
    let mut app = App::new("edges".to_string(), 360, 260);
    let one = app.textbox("one".to_string(), changed);
    let two = app.textbox("two".to_string(), changed);
    let button = app.button("Go".to_string(), submitted);
    let bottom = app.label("A".to_string(), Color::hex(0xffffff), 1);
    let top = app.label("B".to_string(), Color::hex(0xffffff), 1);
    app.place(bottom, Rect::new(20, 120, 80, 30));
    app.place(top, Rect::new(20, 120, 80, 30));
    app.set_draggable(bottom, true);
    app.set_draggable(top, true);

    app.focus(one);
    app.set_max_len(one, 4);
    let i1 = app.insert_char(one, 65);
    let i2 = app.insert_char(one, 66);
    let i3 = app.insert_char(one, 67);
    let i4 = app.insert_char(one, 68);
    let i5 = app.insert_char(one, 69);
    let i6 = app.insert_char(one, 10);
    println!("{} {} {} {} {} {} {}", i1, i2, i3, i4, i5, i6, app.text_of(one));
    let b1 = app.backspace(one);
    let b2 = app.backspace(one);
    let b3 = app.backspace(one);
    let b4 = app.backspace(one);
    let b5 = app.backspace(one);
    println!("{} {} {} {} {} [{}]", b1, b2, b3, b4, b5, app.text_of(one));
    println!("{} {} {}", app.set_text_value(one, "toolong".to_string()), app.set_text_value(one, "ok".to_string()), app.text_of(one));
    app.set_on_submit(one, submitted);
    app.key(13);
    app.key(9);
    println!("{} {} {}", SUBMITS, app.focused == two, app.text_of(one));

    // The later, topmost overlapping label owns the drag; the one below stays.
    app.mouse_down(40, 130);
    app.mouse_move(100, 170);
    app.mouse_up(100, 170);
    let lower = rect_of(&app, bottom);
    let upper = rect_of(&app, top);
    println!("{} {} {} {}", lower.x, lower.y, upper.x, upper.y);

    // A second tween retargets a live one and wins when both finish.
    app.animate_rect(top, Rect::new(240, 180, 80, 30), 100, 3);
    app.advance(2000);
    app.advance(2040);
    println!("{} {} {}", app.active_animations(), rect_of(&app, top).x, rect_of(&app, top).y);
    app.animate_rect(top, Rect::new(160, 100, 80, 30), 100, 0);
    app.advance(2060);
    app.advance(2200);
    let end = rect_of(&app, top);
    println!("{} {} {} {}", app.active_animations(), end.x, end.y, end.w);

    // A drag during the next animation is overwritten by the tween.
    let mid = rect_of(&app, top);
    app.mouse_down(mid.x + 5, mid.y + 5);
    app.mouse_move(mid.x + 35, mid.y + 15);
    app.mouse_up(mid.x + 35, mid.y + 15);
    app.animate_rect(top, Rect::new(60, 60, 80, 30), 100, 0);
    app.advance(2300);
    app.advance(2500);
    let last = rect_of(&app, top);
    println!("{} {} {}", last.x, last.y, app.active_animations());
    button
}

"""


def test_textbox_limits_overlapping_drag_and_tween_retarget(
    tmp_path: Path, capsys
) -> None:
    namespace = _run(tmp_path, TEXT_AND_DRAG_EDGES)
    assert namespace["main"]() == 2
    assert capsys.readouterr().out.strip().split("\n") == [
        "true true true true false false ABCD",
        "true true true true false []",
        "false true ok",
        "1 true ok",
        "20 120 80 160",
        "1 136 167",
        "0 160 100 80",
        "60 60 0",
    ]


GLYPH_WIDTH_LIMIT = """\
include!("std:gui");

fn fnt(path: String) -> String {
    match load_fnt_font(path) {
        Ok(f) => "ok ".to_string() + &f.width.to_string(),
        Err(error) => error,
    }
}

fn xbm(map: String, atlas: String) -> String {
    match load_xbm_font(map, atlas) {
        Ok(f) => "ok ".to_string() + &f.width.to_string(),
        Err(error) => error,
    }
}

fn bdf(path: String) -> String {
    match load_bdf_font(path) {
        Ok(f) => "ok ".to_string() + &f.width.to_string(),
        Err(error) => error,
    }
}

fn main() -> i64 {
    println!("{}", gui_glyph_width_limit());
    println!("{}", fnt("__F55__".to_string()));
    println!("{}", fnt("__F56__".to_string()));
    println!("{}", fnt("__F57__".to_string()));
    println!("{}", fnt("__F64__".to_string()));
    println!("{}", xbm("__MAP__".to_string(), "__ATLAS__".to_string()));
    println!("{}", bdf("__BDF__".to_string()));
    0
}
"""


def _fnt_text(width: int) -> str:
    return f"gui-fnt {width} 1 65 1 6\n0\n"


def test_a_glyph_row_wider_than_56_pixels_is_refused(tmp_path: Path, capsys) -> None:
    for width in (55, 56, 57, 64):
        (tmp_path / f"w{width}.fnt").write_text(_fnt_text(width), encoding="utf-8")
    map_file = tmp_path / "wide.xbm.map"
    map_file.write_text(
        "cell=57 8\nfirst=65\ncount=1\ngrid=1\nadvance=8\n", encoding="utf-8"
    )
    bdf = tmp_path / "wide.bdf"
    bdf.write_text(
        "STARTFONT 2.1\nFONT wide\nSIZE 8 75 75\nFONTBOUNDINGBOX 57 8 0 0\n"
        "CHARS 1\nSTARTCHAR A\nENCODING 65\nDWIDTH 8 0\nBBX 57 8 0 0\n"
        "BITMAP\n7E\n42\n42\n42\n42\n42\n42\n7E\nENDCHAR\nENDFONT\n",
        encoding="utf-8",
    )
    source = (
        GLYPH_WIDTH_LIMIT.replace("__F55__", str(tmp_path / "w55.fnt"))
        .replace("__F56__", str(tmp_path / "w56.fnt"))
        .replace("__F57__", str(tmp_path / "w57.fnt"))
        .replace("__F64__", str(tmp_path / "w64.fnt"))
        .replace("__MAP__", str(map_file))
        .replace("__ATLAS__", str(Path("examples/gui/fonts/tiny.xbm")))
        .replace("__BDF__", str(bdf))
    )
    namespace = _run(tmp_path, source)
    assert namespace["main"]() == 0
    lines = capsys.readouterr().out.strip().split("\n")
    # 56 fits: stride 56 leaves bit 55 as the leftmost pixel, and 2^55 < 2^63.
    # 57 is the first width that pads to stride 64 and puts a pixel on bit 63.
    assert lines[0] == "56"
    assert lines[1] == "ok 55"
    assert lines[2] == "ok 56"
    for line in lines[3:]:
        assert "at most 56" in line


RECT_CLAMP = """\
include!("std:gui");

fn main() -> i64 {
    let square = Rect::new(0, 0, 10, 10);
    let over = square.inset(20);
    println!("{} {} {} {}", over.x, over.y, over.w, over.h);
    println!("{}", over.right() >= over.x && over.is_empty());
    let grown = square.pad(-5, -6);
    println!("{} {} {} {}", grown.x, grown.y, grown.w, grown.h);
    let small = Rect::new(4, 4, 2, 2);
    let tiny = small.inset(8);
    println!("{} {}", tiny.w, tiny.is_empty());
    0
}
"""


def test_insetting_past_the_edge_gives_an_empty_rect(tmp_path: Path, capsys) -> None:
    namespace = _run(tmp_path, RECT_CLAMP)
    assert namespace["main"]() == 0
    assert capsys.readouterr().out.strip().split("\n") == [
        "20 20 0 0",
        "true",
        "-5 -6 20 22",
        "0 true",
    ]


TEXTBOX_BYTES = """\
include!("std:gui");

static mut CHANGES: i64 = 0;

fn changed(_id: i64) { CHANGES = CHANGES + 1; }

fn main() -> i64 {
    let mut app = App::new("text".to_string(), 200, 120);
    let entry = app.textbox("name".to_string(), changed);
    app.set_max_len(entry, 4);
    // The `e` with an accent is two UTF-8 bytes; both are dropped, so `cursor`
    // and `backspace` keep agreeing with `len()`.
    println!("{}", app.set_text_value(entry, "AéB".to_string()));
    println!("{}", app.text_of(entry));
    println!("{}", app.set_text_value(entry, "ABCDE".to_string()));
    println!("{}", app.text_of(entry));
    println!("{}", app.insert_char(entry, 233));
    println!("{}", app.insert_char(entry, 65));
    println!("{} {}", app.text_of(entry), CHANGES);
    println!("{} {} {}", app.backspace(entry), app.backspace(entry), app.backspace(entry));
    println!("[{}]", app.text_of(entry));
    println!("{}", app.backspace(entry));
    entry
}
"""


def test_textboxes_stay_ascii_so_a_byte_is_a_character(tmp_path: Path, capsys) -> None:
    namespace = _run(tmp_path, TEXTBOX_BYTES)
    assert namespace["main"]() == 0
    assert capsys.readouterr().out.strip().split("\n") == [
        "true",
        "AB",
        "false",
        "AB",
        "false",
        "true",
        "ABA 1",
        "true true true",
        "[]",
        "false",
    ]


CARET_AND_CLOSE = """\
include!("std:gui");

fn changed(_id: i64) {}

fn diff(a: Image, b: Image) -> i64 {
    let mut count = 0;
    let mut y = 0;
    while y < a.height {
        let mut x = 0;
        while x < a.width {
            let p = a.get(x, y);
            let q = b.get(x, y);
            if p.r != q.r || p.g != q.g || p.b != q.b { count = count + 1; }
            x = x + 1;
        }
        y = y + 1;
    }
    count
}

fn main() -> i64 {
    let mut app = App::new("caret".to_string(), 220, 140);
    let entry = app.textbox("name".to_string(), changed);
    app.focus(entry);
    app.set_text_value(entry, "AB".to_string());
    // `set_text_value` leaves the cursor at the end; moving it back to the
    // start has to move the caret, so the two renders differ. Rendering the
    // same cursor twice must not differ at all.
    let at_end = app.render();
    let mut node = app.nodes[0].clone();
    node.cursor = 0;
    app.nodes[0] = node.clone();
    let at_start = app.render();
    let again = app.render();
    println!("{} {}", diff(at_end.clone(), at_start.clone()) > 0, diff(at_start.clone(), again.clone()));

    let rect = app.close_button_rect();
    println!("{} {} {} {}", rect.x, rect.y, rect.w, rect.h);
    app.mouse_down(rect.x + 10, rect.y + 10);
    println!("{}", app.is_closed());
    let mut other = App::new("other".to_string(), 220, 140);
    other.mouse_down(rect.x + 10, 90);
    println!("{}", other.is_closed());
    other.request_close();
    println!("{}", other.is_closed());
    0
}
"""


def test_caret_follows_the_cursor_and_the_title_bar_closes(
    tmp_path: Path, capsys
) -> None:
    namespace = _run(tmp_path, CARET_AND_CLOSE)
    assert namespace["main"]() == 0
    assert capsys.readouterr().out.strip().split("\n") == [
        "true 0",
        "190 7 20 20",
        "true",
        "false",
        "true",
    ]


IMAGE_METRICS = """\
include!("std:gui");

fn dark_rows(image: Image) -> String {
    let mut out = "".to_string();
    let mut y = 0;
    while y < image.height {
        let mut lit = 0;
        let mut x = 0;
        while x < image.width {
            if image.get(x, y).r > 0 { lit = lit + 1; }
            x = x + 1;
        }
        if lit > 0 { out = out + &"#".to_string(); } else { out = out + &".".to_string(); }
        y = y + 1;
    }
    out
}

fn main() -> i64 {
    let font = Font::embedded();
    let two = "A\\nA".to_string();
    println!("{} {}", Image::text_height(two.clone(), 1), font.text_height(two.clone(), 1));
    println!("{} {}", Image::text_height(two.clone(), 3), font.text_height(two.clone(), 3));
    let mut image = Image::new(24, 40, Color::hex(0x000000));
    image.draw_text(0, 0, two.clone(), Color::hex(0xffffff), 1);
    println!("{}", dark_rows(image));
    0
}
"""


def test_image_text_metrics_match_the_embedded_font(tmp_path: Path, capsys) -> None:
    namespace = _run(tmp_path, IMAGE_METRICS)
    assert namespace["main"]() == 0
    lines = capsys.readouterr().out.strip().split("\n")
    # 8 px of glyph plus a 2 px lead, twice, minus the trailing lead.
    assert lines[0] == "18 18"
    assert lines[1] == "54 54"
    rows = lines[2]
    assert len(rows) == 40
    # The second line starts at 10, not at 8: that gap is the lead the two
    # functions have to agree on.
    assert rows.index("#") == 0
    assert rows[8:10] == ".."
    assert rows[10] == "#"
