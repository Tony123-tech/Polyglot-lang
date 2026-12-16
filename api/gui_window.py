"""Drive a std:gui App in a native window.

The compiler still produces the model: this module compiles a `.poly` file on
the Python lane, calls its top-level `app() -> App`, and hands each rendered
frame to a platform presenter. Events go back through App's mouse and key
entry points. No widget, layout or font code lives here.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from runtime.gui_presenter import (
    EVENT_CLOSE,
    EVENT_DOWN,
    EVENT_EXPOSE,
    EVENT_KEY,
    EVENT_MOVE,
    EVENT_RESIZE,
    EVENT_UP,
    Event,
    Presenter,
)


class WindowError(RuntimeError):
    """The source has no usable App or the window could not be opened."""


@dataclass
class WindowRunResult:
    frames: int = 0
    events: list[Event] = field(default_factory=list)
    closed_by_user: bool = False


def load_app(source: str | Path) -> object:
    from api.cli import _load_program
    from backends import get_backend

    program = _load_program(str(source))
    namespace = get_backend("python", trusted=True).compile(program)
    entry = namespace.get("app")
    if not callable(entry):
        raise WindowError(f"{source} has no top-level app() -> App")
    app = entry()
    for attribute in (
        "render_content",
        "mouse_move",
        "mouse_down",
        "mouse_up",
        "key",
        "advance",
        "note_frame",
        "poll_timeout_ms",
    ):
        if not hasattr(app, attribute):
            raise WindowError(f"app() returned a value without {attribute}()")
    return app


def _content_size(app: Any) -> tuple[int, int]:
    width = int(app.width)
    height = int(app.height)
    titlebar = int(app.titlebar_height())
    content_height = max(1, height - titlebar)
    return max(1, width), content_height


def _dispatch(app: Any, event: Event) -> bool:
    """Apply one event. Returns False when the window should close."""
    if event.kind == EVENT_CLOSE:
        return False
    if event.kind == EVENT_MOVE:
        app.mouse_move(event.x, event.y)
    elif event.kind == EVENT_DOWN:
        app.mouse_down(event.x, event.y)
    elif event.kind == EVENT_UP:
        app.mouse_up(event.x, event.y)
    elif event.kind == EVENT_KEY:
        if event.code == 27:
            return False
        app.key(event.code)
    return True


def run_window(
    source: str | Path,
    *,
    frames: int | None = None,
    capture: str | Path | None = None,
    timeout_ms: int = 50,
    presenter_factory: type[Presenter] = Presenter,
) -> WindowRunResult:
    if frames is not None and frames < 1:
        raise WindowError("--frames must be at least 1")
    app: Any = load_app(source)
    width, height = _content_size(app)
    result = WindowRunResult()

    def present(presenter: Presenter) -> None:
        presenter.present(app.render_content())
        app.note_frame()
        result.frames += 1

    with presenter_factory(str(app.title), width, height) as presenter:
        app.advance(int(time.monotonic() * 1000))
        present(presenter)
        while frames is None or result.frames < frames:
            wait = max(1, min(timeout_ms, int(app.poll_timeout_ms())))
            event = presenter.poll(wait)
            now = int(time.monotonic() * 1000)
            if event is None:
                if app.advance(now):
                    present(presenter)
                continue
            result.events.append(event)
            app.advance(now)
            if event.kind == EVENT_EXPOSE:
                present(presenter)
                continue
            if event.kind == EVENT_RESIZE:
                continue
            if not _dispatch(app, event):
                result.closed_by_user = True
                break
            present(presenter)
    if capture is not None:
        path = Path(capture)
        path.parent.mkdir(parents=True, exist_ok=True)
        app.render().save_ppm(str(path))
    return result
