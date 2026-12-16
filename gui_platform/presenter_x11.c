// X11 presenter: one Xlib window, one XImage, no toolkit.
//
// Build:
//   cc -O2 -fPIC -shared presenter_x11.c -o libpolygui_presenter.so -lX11

#include "presenter.h"

#include <X11/Xlib.h>
#include <X11/Xutil.h>
#include <X11/Xatom.h>
#include <X11/keysym.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/select.h>

struct polygui_presenter {
    Display *display;
    Window window;
    GC gc;
    XImage *image;
    uint32_t *buffer;
    int width;
    int height;
    Atom wm_delete;
    int close_requested;
};

#if defined(__GNUC__)
static __thread char polygui_error[256];
#else
static char polygui_error[256];
#endif

static void set_error(const char *message) {
    snprintf(polygui_error, sizeof(polygui_error), "%s", message);
}

const char *polygui_last_error(void) {
    return polygui_error;
}

static void drop_image(polygui_presenter *presenter) {
    if (presenter->image != NULL) {
        XDestroyImage(presenter->image);  // also frees image->data
        presenter->image = NULL;
    }
    presenter->buffer = NULL;
}

static int make_image(polygui_presenter *presenter, int width, int height) {
    drop_image(presenter);
    size_t bytes = (size_t)width * (size_t)height * sizeof(uint32_t);
    uint32_t *buffer = (uint32_t *)malloc(bytes);
    if (buffer == NULL) {
        set_error("out of memory for the frame buffer");
        return 0;
    }
    XImage *image = XCreateImage(presenter->display,
                                 DefaultVisual(presenter->display,
                                               DefaultScreen(presenter->display)),
                                 (unsigned int)DefaultDepth(presenter->display,
                                                            DefaultScreen(presenter->display)),
                                 ZPixmap, 0, (char *)buffer, (unsigned int)width,
                                 (unsigned int)height, 32, 0);
    if (image == NULL) {
        free(buffer);
        set_error("XCreateImage failed");
        return 0;
    }
    image->byte_order = LSBFirst;
    image->bitmap_bit_order = LSBFirst;
    presenter->image = image;
    presenter->buffer = buffer;
    return 1;
}

polygui_presenter *polygui_open(const char *title, int width, int height) {
    if (width < 1 || height < 1 || width > 8192 || height > 8192) {
        set_error("window size must be between 1 and 8192 pixels");
        return NULL;
    }
    polygui_presenter *presenter =
        (polygui_presenter *)calloc(1, sizeof(polygui_presenter));
    if (presenter == NULL) {
        set_error("out of memory for the presenter");
        return NULL;
    }
    presenter->display = XOpenDisplay(NULL);
    if (presenter->display == NULL) {
        set_error("cannot open the X display; is DISPLAY set?");
        free(presenter);
        return NULL;
    }
    int screen = DefaultScreen(presenter->display);
    int depth = DefaultDepth(presenter->display, screen);
    if (depth < 24) {
        set_error("the X display needs at least 24 bits of colour");
        XCloseDisplay(presenter->display);
        free(presenter);
        return NULL;
    }
    presenter->width = width;
    presenter->height = height;
    presenter->window =
        XCreateSimpleWindow(presenter->display, RootWindow(presenter->display, screen),
                            0, 0, (unsigned int)width, (unsigned int)height, 0,
                            BlackPixel(presenter->display, screen),
                            BlackPixel(presenter->display, screen));
    if (presenter->window == 0) {
        set_error("XCreateSimpleWindow failed");
        XCloseDisplay(presenter->display);
        free(presenter);
        return NULL;
    }
    XStoreName(presenter->display, presenter->window,
               title == NULL ? "Polyglot" : title);
    XSelectInput(presenter->display, presenter->window,
                 ExposureMask | StructureNotifyMask | KeyPressMask |
                     ButtonPressMask | ButtonReleaseMask | PointerMotionMask |
                     FocusChangeMask);
    presenter->wm_delete =
        XInternAtom(presenter->display, "WM_DELETE_WINDOW", False);
    XSetWMProtocols(presenter->display, presenter->window, &presenter->wm_delete, 1);
    presenter->gc = XCreateGC(presenter->display, presenter->window, 0, NULL);
    if (presenter->gc == NULL) {
        set_error("XCreateGC failed");
        XDestroyWindow(presenter->display, presenter->window);
        XCloseDisplay(presenter->display);
        free(presenter);
        return NULL;
    }
    if (!make_image(presenter, width, height)) {
        XFreeGC(presenter->display, presenter->gc);
        XDestroyWindow(presenter->display, presenter->window);
        XCloseDisplay(presenter->display);
        free(presenter);
        return NULL;
    }
    XMapWindow(presenter->display, presenter->window);
    XFlush(presenter->display);
    return presenter;
}

int polygui_present(polygui_presenter *presenter, const uint32_t *pixels,
                    int width, int height) {
    if (presenter == NULL || pixels == NULL) {
        set_error("present needs a presenter and a pixel buffer");
        return 0;
    }
    if (width != presenter->width || height != presenter->height) {
        if (!make_image(presenter, width, height)) {
            return 0;
        }
        presenter->width = width;
        presenter->height = height;
    }
    size_t count = (size_t)width * (size_t)height;
    for (size_t i = 0; i < count; i++) {
        presenter->buffer[i] = pixels[i] & 0x00ffffffu;
    }
    XPutImage(presenter->display, presenter->window, presenter->gc,
              presenter->image, 0, 0, 0, 0, (unsigned int)width,
              (unsigned int)height);
    XFlush(presenter->display);
    return 1;
}

uintptr_t polygui_native_handle(polygui_presenter *presenter) {
    if (presenter == NULL) {
        return 0;
    }
    return (uintptr_t)presenter->window;
}

static int translate_event(polygui_presenter *presenter, XEvent *native,
                           polygui_event *event) {
    memset(event, 0, sizeof(*event));
    switch (native->type) {
    case Expose:
        if (native->xexpose.count != 0) {
            return 0;
        }
        event->kind = POLYGUI_EVENT_EXPOSE;
        event->width = presenter->width;
        event->height = presenter->height;
        return 1;
    case ConfigureNotify:
        event->kind = POLYGUI_EVENT_RESIZE;
        event->width = native->xconfigure.width;
        event->height = native->xconfigure.height;
        return 1;
    case MotionNotify:
        event->kind = POLYGUI_EVENT_MOVE;
        event->x = native->xmotion.x;
        event->y = native->xmotion.y;
        return 1;
    case ButtonPress:
        if (native->xbutton.button != Button1) {
            return 0;
        }
        event->kind = POLYGUI_EVENT_DOWN;
        event->x = native->xbutton.x;
        event->y = native->xbutton.y;
        event->code = 1;
        return 1;
    case ButtonRelease:
        if (native->xbutton.button != Button1) {
            return 0;
        }
        event->kind = POLYGUI_EVENT_UP;
        event->x = native->xbutton.x;
        event->y = native->xbutton.y;
        event->code = 1;
        return 1;
    case KeyPress: {
        KeySym symbol = XLookupKeysym(&native->xkey, 0);
        int code = 0;
        if (symbol == XK_Tab) {
            code = 9;
        } else if (symbol == XK_Return || symbol == XK_KP_Enter) {
            code = 13;
        } else if (symbol == XK_space) {
            code = 32;
        } else if (symbol == XK_BackSpace) {
            code = 8;
        } else if (symbol == XK_Escape) {
            code = 27;
        } else if (symbol > 0 && symbol < 128) {
            code = (int)symbol;
        }
        if (code == 0) {
            return 0;
        }
        event->kind = POLYGUI_EVENT_KEY;
        event->code = code;
        return 1;
    }
    case ClientMessage:
        if ((Atom)native->xclient.data.l[0] == presenter->wm_delete) {
            presenter->close_requested = 1;
            event->kind = POLYGUI_EVENT_CLOSE;
            return 1;
        }
        return 0;
    case DestroyNotify:
        presenter->close_requested = 1;
        event->kind = POLYGUI_EVENT_CLOSE;
        return 1;
    default:
        return 0;
    }
}

int polygui_poll(polygui_presenter *presenter, polygui_event *event,
                 int timeout_ms) {
    if (presenter == NULL || event == NULL) {
        set_error("poll needs a presenter and an event");
        return -1;
    }
    if (presenter->close_requested && !XPending(presenter->display)) {
        memset(event, 0, sizeof(*event));
        event->kind = POLYGUI_EVENT_CLOSE;
        return 1;
    }
    for (;;) {
        while (XPending(presenter->display)) {
            XEvent native;
            XNextEvent(presenter->display, &native);
            if (translate_event(presenter, &native, event)) {
                return 1;
            }
        }
        if (timeout_ms == 0) {
            return 0;
        }
        int fd = ConnectionNumber(presenter->display);
        fd_set read_set;
        FD_ZERO(&read_set);
        FD_SET(fd, &read_set);
        struct timeval timeout;
        struct timeval *timeout_pointer = NULL;
        if (timeout_ms > 0) {
            timeout.tv_sec = timeout_ms / 1000;
            timeout.tv_usec = (timeout_ms % 1000) * 1000;
            timeout_pointer = &timeout;
        }
        int ready = select(fd + 1, &read_set, NULL, NULL, timeout_pointer);
        if (ready < 0) {
            set_error("select failed while waiting for an X event");
            return -1;
        }
        if (ready == 0) {
            return 0;
        }
    }
}

void polygui_close(polygui_presenter *presenter) {
    if (presenter == NULL) {
        return;
    }
    drop_image(presenter);
    if (presenter->gc != NULL) {
        XFreeGC(presenter->display, presenter->gc);
    }
    if (presenter->window != 0) {
        XDestroyWindow(presenter->display, presenter->window);
    }
    if (presenter->display != NULL) {
        XCloseDisplay(presenter->display);
    }
    free(presenter);
}
