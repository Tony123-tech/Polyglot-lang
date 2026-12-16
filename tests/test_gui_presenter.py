"""The platform presenter boundary and the `polyglot window` path."""

from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Self

import pytest

from api.gui_window import WindowError, load_app, run_window
from runtime.gui_presenter import (
    EVENT_DOWN,
    EVENT_EXPOSE,
    EVENT_KEY,
    EVENT_MOVE,
    EVENT_UP,
    Presenter,
    ensure_library,
)

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "examples" / "gui" / "window.poly"


class Frame:
    def __init__(self, width: int, height: int) -> None:
        self.width = width
        self.height = height
        self.pixels = [0x00FFFFFF] * (width * height)
        for y in range(2, 6):
            for x in range(2, 6):
                self.pixels[y * width + x] = 0x00FF0000


def _xlib():
    x11 = ctypes.CDLL("libX11.so.6")
    x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
    x11.XOpenDisplay.restype = ctypes.c_void_p
    x11.XGetImage.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_ulong,
        ctypes.c_int,
    ]
    x11.XGetImage.restype = ctypes.c_void_p
    x11.XGetPixel.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_int]
    x11.XGetPixel.restype = ctypes.c_ulong
    x11.XDestroyImage.argtypes = [ctypes.c_void_p]
    x11.XCloseDisplay.argtypes = [ctypes.c_void_p]
    x11.XWarpPointer.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_int,
        ctypes.c_uint,
        ctypes.c_uint,
        ctypes.c_int,
        ctypes.c_int,
    ]
    x11.XSetInputFocus.argtypes = [
        ctypes.c_void_p,
        ctypes.c_ulong,
        ctypes.c_int,
        ctypes.c_ulong,
    ]
    x11.XFlush.argtypes = [ctypes.c_void_p]
    return x11


def _probe_display() -> bool:
    x11 = _xlib()
    handle = x11.XOpenDisplay(os.environ["DISPLAY"].encode())
    if not handle:
        return False
    x11.XCloseDisplay(handle)
    return True


def _display() -> ctypes.c_void_p:
    x11 = _xlib()
    handle = x11.XOpenDisplay(os.environ["DISPLAY"].encode())
    assert handle, f"cannot open {os.environ.get('DISPLAY')}"
    return handle


def _read_pixel(window: int, x: int, y: int) -> int:
    x11 = _xlib()
    display = _display()
    image = x11.XGetImage(display, window, x, y, 1, 1, 0xFFFFFFFF, 2)
    assert image
    try:
        return int(x11.XGetPixel(image, 0, 0))
    finally:
        x11.XDestroyImage(image)
        x11.XCloseDisplay(display)


def _pointer(window: int, x: int, y: int) -> None:
    x11 = _xlib()
    display = _display()
    x11.XWarpPointer(display, 0, window, 0, 0, 0, 0, x, y)
    x11.XFlush(display)
    x11.XCloseDisplay(display)


def _fake_button(pressed: bool) -> None:
    xtst = ctypes.CDLL("libXtst.so.6")
    xtst.XTestFakeButtonEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_int,
        ctypes.c_ulong,
    ]
    display = _display()
    xtst.XTestFakeButtonEvent(display, 1, 1 if pressed else 0, 0)
    _xlib().XFlush(display)
    _xlib().XCloseDisplay(display)


def _fake_key(keysym: int) -> None:
    x11 = _xlib()
    xtst = ctypes.CDLL("libXtst.so.6")
    xtst.XTestFakeKeyEvent.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_int,
        ctypes.c_ulong,
    ]
    x11.XKeysymToKeycode.argtypes = [ctypes.c_void_p, ctypes.c_ulong]
    x11.XKeysymToKeycode.restype = ctypes.c_ubyte
    display = _display()
    keycode = x11.XKeysymToKeycode(display, keysym)
    xtst.XTestFakeKeyEvent(display, keycode, 1, 0)
    xtst.XTestFakeKeyEvent(display, keycode, 0, 0)
    x11.XFlush(display)
    x11.XCloseDisplay(display)


@pytest.fixture
def display():
    if sys.platform != "linux" or shutil.which("Xvfb") is None:
        pytest.skip("Xvfb is not available")

    previous = os.environ.get("DISPLAY")
    process = None
    number = 0
    for attempt in range(8):
        number = 100 + (os.getpid() + attempt * 13) % 100
        if Path(f"/tmp/.X{number}-lock").exists():
            continue
        process = subprocess.Popen(
            ["Xvfb", f":{number}", "-screen", "0", "800x600x24", "-nolisten", "tcp"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        os.environ["DISPLAY"] = f":{number}"
        for _ in range(80):
            if _probe_display():
                break
            if process.poll() is not None:
                break
            time.sleep(0.05)
        else:
            pass
        if _probe_display():
            break
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
        for path in (Path(f"/tmp/.X{number}-lock"), Path(f"/tmp/.X11-unix/X{number}")):
            try:
                path.unlink()
            except OSError:
                pass
        process = None
    else:
        if previous is None:
            os.environ.pop("DISPLAY", None)
        else:
            os.environ["DISPLAY"] = previous
        pytest.fail("could not start an Xvfb display")
    try:
        yield
    finally:
        if previous is None:
            os.environ.pop("DISPLAY", None)
        else:
            os.environ["DISPLAY"] = previous
        if process is not None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()


@pytest.mark.xdist_group("gui_window")
def test_x11_presents_pixels_and_routes_events(display) -> None:
    if shutil.which("cc") is None:
        pytest.skip("no C compiler")
    ensure_library(force=True)
    with Presenter("Probe", 64, 48) as presenter:
        frame = Frame(64, 48)
        for _ in range(30):
            event = presenter.poll(100)
            if event is not None and event.kind == EVENT_EXPOSE:
                presenter.present(frame)
                break
        else:
            pytest.fail("the X11 window never exposed")
        assert _read_pixel(presenter.native_handle, 2, 2) == 0x00FF0000
        assert _read_pixel(presenter.native_handle, 0, 0) == 0x00FFFFFF

        _pointer(presenter.native_handle, 4, 4)
        event = presenter.poll(200)
        assert event is not None and event.kind == EVENT_MOVE
        assert (event.x, event.y) == (4, 4)

        _fake_button(True)
        event = presenter.poll(200)
        assert event is not None and event.kind == EVENT_DOWN
        assert (event.x, event.y) == (4, 4)
        _fake_button(False)
        event = presenter.poll(200)
        assert event is not None and event.kind == EVENT_UP

        x11 = _xlib()
        x11_display = _display()
        x11.XSetInputFocus(x11_display, presenter.native_handle, 2, 0)
        x11.XFlush(x11_display)
        x11.XCloseDisplay(x11_display)
        _fake_key(0xFF09)
        event = presenter.poll(200)
        assert event is not None and event.kind == EVENT_KEY
        assert event.code == 9

        # Backspace is a keysym above ASCII; the presenter maps it to code 8.
        _fake_key(0xFF08)
        event = presenter.poll(200)
        assert event is not None and event.kind == EVENT_KEY
        assert event.code == 8


def test_window_requires_an_app(tmp_path: Path) -> None:
    source = tmp_path / "no_app.poly"
    source.write_text(
        'include!("std:gui");\nfn main() -> i64 { 0 }\n', encoding="utf-8"
    )
    with pytest.raises(WindowError, match=r"top-level app\(\) -> App"):
        load_app(source)


@pytest.mark.xdist_group("gui_window")
def test_window_cli_captures_a_frame(tmp_path: Path) -> None:
    if shutil.which("xvfb-run") is None:
        pytest.skip("xvfb-run is not available")
    capture = tmp_path / "window.ppm"
    completed = subprocess.run(
        [
            "xvfb-run",
            "-a",
            sys.executable,
            "-m",
            "api.cli",
            "window",
            str(EXAMPLE),
            "--frames",
            "1",
            "--capture",
            str(capture),
        ],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=180,
        check=False,
    )
    assert completed.returncode == 0, completed.stderr
    assert capture.read_text(encoding="utf-8").splitlines()[:2] == ["P3", "400 260"]


class RecordingPresenter:
    """A presenter that never opens a window and records every frame."""

    last: RecordingPresenter | None = None

    def __init__(self, title: str, width: int, height: int) -> None:
        RecordingPresenter.last = self
        self.title = title
        self.width = width
        self.height = height
        self.frames: list[object] = []
        self.polls: list[int] = []

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def present(self, frame: object) -> None:
        self.frames.append(frame)

    def poll(self, timeout_ms: int) -> None:
        self.polls.append(timeout_ms)


def test_window_loop_ticks_the_timer_and_repaints(tmp_path: Path) -> None:
    source = tmp_path / "ticking.poly"
    source.write_text(
        'include!("std:gui");\n'
        "fn app() -> App {\n"
        '    let mut app = App::new("tick".to_string(), 64, 48);\n'
        "    app.set_frame_delay(16);\n"
        '    app.label("tick".to_string(), Color::rgb(0, 0, 0), 1);\n'
        "    app\n"
        "}\n",
        encoding="utf-8",
    )
    result = run_window(source, frames=2, presenter_factory=RecordingPresenter)
    assert result.frames == 2
    assert result.events == []
    presenter = RecordingPresenter.last
    assert presenter is not None
    assert all(poll <= 16 for poll in presenter.polls)
