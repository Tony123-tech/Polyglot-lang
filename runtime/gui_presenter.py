"""Load a platform presenter and turn its events into plain Python values.

The presenter is a small C shared library under gui_platform. It owns only a
window and a pixel buffer; the widget model stays in stdlib/gui.poly. This
module is the host-side bridge used by `polyglot window` and by the tests.
"""

from __future__ import annotations

import ctypes
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from _compat import Self

PROJECT_ROOT = Path(__file__).resolve().parent.parent
SOURCE_DIR = PROJECT_ROOT / "gui_platform"
BUILD_DIR = PROJECT_ROOT / "build" / "gui_presenter"

EVENT_NONE = 0
EVENT_CLOSE = 1
EVENT_MOVE = 2
EVENT_DOWN = 3
EVENT_UP = 4
EVENT_KEY = 5
EVENT_EXPOSE = 6
EVENT_RESIZE = 7


class PresenterError(RuntimeError):
    """The presenter could not be built, loaded or driven."""


@dataclass(frozen=True)
class Event:
    kind: int
    x: int = 0
    y: int = 0
    code: int = 0
    width: int = 0
    height: int = 0


class _CEvent(ctypes.Structure):
    _fields_ = [
        ("kind", ctypes.c_int),
        ("x", ctypes.c_int),
        ("y", ctypes.c_int),
        ("code", ctypes.c_int),
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
    ]


def _library_name() -> str:
    if sys.platform == "darwin":
        return "libpolygui_presenter.dylib"
    if sys.platform.startswith("win"):
        return "polygui_presenter.dll"
    return "libpolygui_presenter.so"


def _source_name() -> str:
    if sys.platform == "darwin":
        return "presenter_cocoa.m"
    if sys.platform.startswith("win"):
        return "presenter_win32.c"
    return "presenter_x11.c"


def _build_command(source: Path, output: Path) -> list[str] | None:
    if sys.platform == "darwin":
        compiler = os.environ.get("CC") or shutil.which("clang") or shutil.which("cc")
        if compiler is None:
            return None
        return [
            compiler,
            "-O2",
            "-fPIC",
            "-dynamiclib",
            "-fobjc-arc",
            str(source),
            "-o",
            str(output),
            "-framework",
            "Cocoa",
            "-framework",
            "CoreGraphics",
        ]
    if sys.platform.startswith("win"):
        compiler = os.environ.get("CC") or shutil.which("clang") or shutil.which("cc")
        if compiler is None:
            return None
        return [
            compiler,
            "-O2",
            "-shared",
            str(source),
            "-o",
            str(output),
            "-luser32",
            "-lgdi32",
        ]
    compiler = os.environ.get("CC") or shutil.which("cc") or shutil.which("clang")
    if compiler is None:
        return None
    return [
        compiler,
        "-O2",
        "-fPIC",
        "-shared",
        str(source),
        "-o",
        str(output),
        "-lX11",
    ]


def ensure_library(force: bool = False) -> Path:
    """Build the presenter for this platform when it is missing or stale."""
    source = SOURCE_DIR / _source_name()
    output = BUILD_DIR / _library_name()
    if not source.is_file():
        raise PresenterError(f"presenter source is missing: {source}")
    if (
        not force
        and output.is_file()
        and output.stat().st_mtime >= source.stat().st_mtime
        and output.stat().st_size > 0
    ):
        return output
    command = _build_command(source, output)
    if command is None:
        raise PresenterError("no C compiler is available to build the presenter")
    BUILD_DIR.mkdir(parents=True, exist_ok=True)
    try:
        completed = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise PresenterError(f"presenter build failed: {error}") from error
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout).strip()
        raise PresenterError(f"presenter build failed:\n{detail}")
    if not output.is_file():
        raise PresenterError("presenter build produced no library")
    return output


class Presenter:
    """One native window, driven from the Python process."""

    def __init__(self, title: str, width: int, height: int) -> None:
        if width < 1 or height < 1:
            raise PresenterError("window size must be positive")
        library_path = Path(
            os.environ.get("POLYGLOT_GUI_PRESENTER") or ensure_library()
        )
        try:
            self._library = ctypes.CDLL(str(library_path))
        except OSError as error:
            raise PresenterError(f"cannot load {library_path}: {error}") from error
        self._library.polygui_open.argtypes = [
            ctypes.c_char_p,
            ctypes.c_int,
            ctypes.c_int,
        ]
        self._library.polygui_open.restype = ctypes.c_void_p
        self._library.polygui_present.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(ctypes.c_uint32),
            ctypes.c_int,
            ctypes.c_int,
        ]
        self._library.polygui_present.restype = ctypes.c_int
        self._library.polygui_poll.argtypes = [
            ctypes.c_void_p,
            ctypes.POINTER(_CEvent),
            ctypes.c_int,
        ]
        self._library.polygui_poll.restype = ctypes.c_int
        self._library.polygui_native_handle.argtypes = [ctypes.c_void_p]
        self._library.polygui_native_handle.restype = ctypes.c_size_t
        self._library.polygui_close.argtypes = [ctypes.c_void_p]
        self._library.polygui_close.restype = None
        self._library.polygui_last_error.argtypes = []
        self._library.polygui_last_error.restype = ctypes.c_char_p
        title_bytes = title.encode("utf-8", "replace")
        self._handle = self._library.polygui_open(title_bytes, width, height)
        if not self._handle:
            raise PresenterError(self.last_error() or "polygui_open failed")
        self.width = width
        self.height = height

    def last_error(self) -> str:
        value = self._library.polygui_last_error()
        return value.decode("utf-8", "replace") if value else ""

    @property
    def native_handle(self) -> int:
        return int(self._library.polygui_native_handle(self._handle))

    def present(self, image: Any) -> None:
        width = int(image.width)
        height = int(image.height)
        pixels = image.pixels
        count = width * height
        if len(pixels) != count:
            raise PresenterError("image pixel count does not match its size")
        buffer = (ctypes.c_uint32 * count)(
            *[int(pixel) & 0xFFFFFFFF for pixel in pixels]
        )
        if not self._library.polygui_present(self._handle, buffer, width, height):
            raise PresenterError(self.last_error() or "polygui_present failed")
        self.width = width
        self.height = height

    def poll(self, timeout_ms: int = 0) -> Event | None:
        event = _CEvent()
        result = self._library.polygui_poll(
            self._handle, ctypes.byref(event), timeout_ms
        )
        if result < 0:
            raise PresenterError(self.last_error() or "polygui_poll failed")
        if result == 0:
            return None
        return Event(
            kind=event.kind,
            x=event.x,
            y=event.y,
            code=event.code,
            width=event.width,
            height=event.height,
        )

    def close(self) -> None:
        if getattr(self, "_handle", None):
            self._library.polygui_close(self._handle)
            self._handle = None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()


def platform_summary() -> str:
    return f"{platform.system()} {platform.machine()} / {_source_name()}"
