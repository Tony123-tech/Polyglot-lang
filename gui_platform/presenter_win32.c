// Win32 presenter: one window and a top-down 32-bit DIB, no toolkit.
//
// Build with MinGW:
//   cc -O2 -shared presenter_win32.c -o polygui_presenter.dll -luser32 -lgdi32
// or with MSVC:
//   cl /LD presenter_win32.c user32.lib gdi32.lib

#include "presenter.h"

#ifdef _WIN32

#include <windows.h>
#include <windowsx.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

struct polygui_presenter {
    HWND window;
    uint32_t *buffer;
    int width;
    int height;
    int close_requested;
    int have_event;
    polygui_event event;
};

static const char *window_class = "PolyglotPresenterWindow";
static int class_registered = 0;

#if defined(_MSC_VER)
static __declspec(thread) char polygui_error[256];
#else
static __thread char polygui_error[256];
#endif

static void set_error(const char *message) {
    snprintf(polygui_error, sizeof(polygui_error), "%s", message);
}

const char *polygui_last_error(void) {
    return polygui_error;
}

static void push_event(polygui_presenter *presenter, int kind, int x, int y,
                       int code, int width, int height) {
    if (presenter->have_event) {
        return;
    }
    presenter->event.kind = kind;
    presenter->event.x = x;
    presenter->event.y = y;
    presenter->event.code = code;
    presenter->event.width = width;
    presenter->event.height = height;
    presenter->have_event = 1;
}

static void paint(polygui_presenter *presenter, HDC dc) {
    if (presenter->buffer == NULL || presenter->width < 1 ||
        presenter->height < 1) {
        return;
    }
    BITMAPINFO info;
    memset(&info, 0, sizeof(info));
    info.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    info.bmiHeader.biWidth = presenter->width;
    info.bmiHeader.biHeight = -presenter->height;
    info.bmiHeader.biPlanes = 1;
    info.bmiHeader.biBitCount = 32;
    info.bmiHeader.biCompression = BI_RGB;
    StretchDIBits(dc, 0, 0, presenter->width, presenter->height, 0, 0,
                  presenter->width, presenter->height, presenter->buffer,
                  &info, DIB_RGB_COLORS, SRCCOPY);
}

static LRESULT CALLBACK window_proc(HWND window, UINT message, WPARAM wparam,
                                    LPARAM lparam) {
    polygui_presenter *presenter =
        (polygui_presenter *)GetWindowLongPtr(window, GWLP_USERDATA);
    switch (message) {
    case WM_NCCREATE: {
        CREATESTRUCT *create = (CREATESTRUCT *)lparam;
        SetWindowLongPtr(window, GWLP_USERDATA,
                         (LONG_PTR)create->lpCreateParams);
        return TRUE;
    }
    case WM_PAINT: {
        PAINTSTRUCT paint_struct;
        HDC dc = BeginPaint(window, &paint_struct);
        if (presenter != NULL) {
            paint(presenter, dc);
        }
        EndPaint(window, &paint_struct);
        return 0;
    }
    case WM_MOUSEMOVE:
        if (presenter != NULL) {
            push_event(presenter, POLYGUI_EVENT_MOVE, GET_X_LPARAM(lparam),
                       GET_Y_LPARAM(lparam), 0, 0, 0);
        }
        return 0;
    case WM_LBUTTONDOWN:
        if (presenter != NULL) {
            push_event(presenter, POLYGUI_EVENT_DOWN, GET_X_LPARAM(lparam),
                       GET_Y_LPARAM(lparam), 1, 0, 0);
        }
        return 0;
    case WM_LBUTTONUP:
        if (presenter != NULL) {
            push_event(presenter, POLYGUI_EVENT_UP, GET_X_LPARAM(lparam),
                       GET_Y_LPARAM(lparam), 1, 0, 0);
        }
        return 0;
    case WM_KEYDOWN:
        if (presenter != NULL) {
            int code = 0;
            if (wparam == VK_TAB) {
                code = 9;
            } else if (wparam == VK_RETURN) {
                code = 13;
            } else if (wparam == VK_SPACE) {
                code = 32;
            } else if (wparam == VK_ESCAPE) {
                code = 27;
            } else if (wparam > 0 && wparam < 128) {
                code = (int)wparam;
            }
            if (code != 0) {
                push_event(presenter, POLYGUI_EVENT_KEY, 0, 0, code, 0, 0);
            }
        }
        return 0;
    case WM_CLOSE:
        if (presenter != NULL) {
            presenter->close_requested = 1;
            push_event(presenter, POLYGUI_EVENT_CLOSE, 0, 0, 0, 0, 0);
        }
        return 0;
    case WM_DESTROY:
        if (presenter != NULL) {
            presenter->close_requested = 1;
        }
        PostQuitMessage(0);
        return 0;
    default:
        return DefWindowProc(window, message, wparam, lparam);
    }
}

static int register_class(void) {
    if (class_registered) {
        return 1;
    }
    WNDCLASSA klass;
    memset(&klass, 0, sizeof(klass));
    klass.style = CS_HREDRAW | CS_VREDRAW | CS_OWNDC;
    klass.lpfnWndProc = window_proc;
    klass.hInstance = GetModuleHandle(NULL);
    klass.hCursor = LoadCursor(NULL, IDC_ARROW);
    klass.hbrBackground = (HBRUSH)(COLOR_WINDOW + 1);
    klass.lpszClassName = window_class;
    if (!RegisterClassA(&klass)) {
        set_error("RegisterClass failed");
        return 0;
    }
    class_registered = 1;
    return 1;
}

polygui_presenter *polygui_open(const char *title, int width, int height) {
    if (width < 1 || height < 1 || width > 8192 || height > 8192) {
        set_error("window size must be between 1 and 8192 pixels");
        return NULL;
    }
    if (!register_class()) {
        return NULL;
    }
    polygui_presenter *presenter =
        (polygui_presenter *)calloc(1, sizeof(polygui_presenter));
    if (presenter == NULL) {
        set_error("out of memory for the presenter");
        return NULL;
    }
    presenter->width = width;
    presenter->height = height;
    presenter->buffer =
        (uint32_t *)calloc((size_t)width * (size_t)height, sizeof(uint32_t));
    if (presenter->buffer == NULL) {
        set_error("out of memory for the frame buffer");
        free(presenter);
        return NULL;
    }
    RECT rectangle = {0, 0, width, height};
    AdjustWindowRectEx(&rectangle, WS_OVERLAPPEDWINDOW, FALSE, 0);
    presenter->window = CreateWindowExA(
        0, window_class, title == NULL ? "Polyglot" : title, WS_OVERLAPPEDWINDOW,
        CW_USEDEFAULT, CW_USEDEFAULT, rectangle.right - rectangle.left,
        rectangle.bottom - rectangle.top, NULL, NULL, GetModuleHandle(NULL),
        presenter);
    if (presenter->window == NULL) {
        set_error("CreateWindowEx failed");
        free(presenter->buffer);
        free(presenter);
        return NULL;
    }
    ShowWindow(presenter->window, SW_SHOW);
    UpdateWindow(presenter->window);
    return presenter;
}

int polygui_present(polygui_presenter *presenter, const uint32_t *pixels,
                    int width, int height) {
    if (presenter == NULL || pixels == NULL) {
        set_error("present needs a presenter and a pixel buffer");
        return 0;
    }
    if (width != presenter->width || height != presenter->height) {
        uint32_t *buffer = (uint32_t *)realloc(
            presenter->buffer, (size_t)width * (size_t)height * sizeof(uint32_t));
        if (buffer == NULL) {
            set_error("out of memory while resizing the frame buffer");
            return 0;
        }
        presenter->buffer = buffer;
        presenter->width = width;
        presenter->height = height;
    }
    size_t count = (size_t)width * (size_t)height;
    for (size_t i = 0; i < count; i++) {
        presenter->buffer[i] = pixels[i] & 0x00ffffffu;
    }
    InvalidateRect(presenter->window, NULL, FALSE);
    UpdateWindow(presenter->window);
    return 1;
}

uintptr_t polygui_native_handle(polygui_presenter *presenter) {
    if (presenter == NULL) {
        return 0;
    }
    return (uintptr_t)presenter->window;
}

int polygui_poll(polygui_presenter *presenter, polygui_event *event,
                 int timeout_ms) {
    if (presenter == NULL || event == NULL) {
        set_error("poll needs a presenter and an event");
        return -1;
    }
    if (presenter->have_event) {
        *event = presenter->event;
        presenter->have_event = 0;
        return 1;
    }
    if (presenter->close_requested) {
        memset(event, 0, sizeof(*event));
        event->kind = POLYGUI_EVENT_CLOSE;
        return 1;
    }
    MSG message;
    if (timeout_ms == 0) {
        while (PeekMessageA(&message, NULL, 0, 0, PM_REMOVE)) {
            TranslateMessage(&message);
            DispatchMessageA(&message);
        }
    } else {
        DWORD timeout = timeout_ms < 0 ? INFINITE : (DWORD)timeout_ms;
        MsgWaitForMultipleObjects(0, NULL, FALSE, timeout, QS_ALLINPUT);
        while (PeekMessageA(&message, NULL, 0, 0, PM_REMOVE)) {
            TranslateMessage(&message);
            DispatchMessageA(&message);
        }
    }
    if (presenter->have_event) {
        *event = presenter->event;
        presenter->have_event = 0;
        return 1;
    }
    if (presenter->close_requested) {
        memset(event, 0, sizeof(*event));
        event->kind = POLYGUI_EVENT_CLOSE;
        return 1;
    }
    return 0;
}

void polygui_close(polygui_presenter *presenter) {
    if (presenter == NULL) {
        return;
    }
    if (presenter->window != NULL) {
        DestroyWindow(presenter->window);
    }
    free(presenter->buffer);
    free(presenter);
}

#endif
