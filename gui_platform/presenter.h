// The platform boundary for std:gui.
//
// A presenter owns a native window, copies one ARGB frame into it, and turns
// native input into the small event vocabulary below. It knows nothing about
// widgets, layout or fonts; the model lives in stdlib/gui.poly.
//
// Every backend implements the same C ABI so the Python bridge can load one
// shared library at run time:
//
//   Linux/BSD  presenter_x11.c    -lX11
//   macOS      presenter_cocoa.m  -framework Cocoa -framework CoreGraphics
//   Windows    presenter_win32.c  -luser32 -lgdi32
//
// Pixels are 0xAARRGGBB. A presenter may ignore alpha because std:gui hands it
// an already composited frame; it must not premultiply or colour-manage the
// buffer. Coordinates in events are client-area pixels with the origin at the
// top-left, matching App's content coordinates. The OS draws the window frame,
// so a windowed program presents render_content(), not render().

#ifndef POLYGLOT_GUI_PRESENTER_H
#define POLYGLOT_GUI_PRESENTER_H

#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

typedef struct polygui_presenter polygui_presenter;

enum polygui_event_kind {
    POLYGUI_EVENT_NONE = 0,
    POLYGUI_EVENT_CLOSE = 1,
    POLYGUI_EVENT_MOVE = 2,
    POLYGUI_EVENT_DOWN = 3,
    POLYGUI_EVENT_UP = 4,
    POLYGUI_EVENT_KEY = 5,
    POLYGUI_EVENT_EXPOSE = 6,
    POLYGUI_EVENT_RESIZE = 7
};

typedef struct polygui_event {
    int kind;
    int x;
    int y;
    int code;
    int width;
    int height;
} polygui_event;

// Open a window whose client area is width x height. Returns NULL on failure;
// polygui_last_error() then names the reason. The call must happen on the
// process main thread on macOS.
polygui_presenter *polygui_open(const char *title, int width, int height);

// Copy one frame. `pixels` holds width * height values in row-major order.
// Returns 1 on success and 0 on failure.
int polygui_present(polygui_presenter *presenter, const uint32_t *pixels,
                    int width, int height);

// Wait up to timeout_ms for one event. Returns 1 when an event was written,
// 0 on timeout and -1 on failure. A negative timeout waits forever.
int polygui_poll(polygui_presenter *presenter, polygui_event *event,
                 int timeout_ms);

// The native window handle: an X11 Window, an HWND or an NSWindow pointer.
// Tests use it to inspect the surface; portable code should not need it.
uintptr_t polygui_native_handle(polygui_presenter *presenter);

void polygui_close(polygui_presenter *presenter);

// The last failure on the calling thread, or an empty string.
const char *polygui_last_error(void);

#ifdef __cplusplus
}
#endif

#endif
