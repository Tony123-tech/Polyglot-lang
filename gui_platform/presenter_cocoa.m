// Cocoa presenter: one NSWindow and a CoreGraphics image, no toolkit.
//
// Build:
//   cc -O2 -fPIC -dynamiclib -fobjc-arc presenter_cocoa.m \
//      -o libpolygui_presenter.dylib -framework Cocoa -framework CoreGraphics
//
// Must be opened on the process main thread; AppKit owns the run loop.

#include "presenter.h"

#ifdef __APPLE__

#import <Cocoa/Cocoa.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

@class PGView;

struct polygui_presenter {
    void *window;
    void *view;
    void *delegate;
    uint32_t *buffer;
    int width;
    int height;
    int close_requested;
    int have_event;
    polygui_event event;
};

static char polygui_error[256];

static void set_error(const char *message) {
    snprintf(polygui_error, sizeof(polygui_error), "%s", message);
}

const char *polygui_last_error(void) {
    return polygui_error;
}

static void push_event(polygui_presenter *presenter, int kind, int x, int y,
                       int code, int width, int height) {
    if (presenter == NULL || presenter->have_event) {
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

@interface PGView : NSView {
  @public
    polygui_presenter *owner;
    uint32_t *pixels;
    int pixel_width;
    int pixel_height;
}
@end

@implementation PGView

- (BOOL)isFlipped {
    return NO;
}

- (BOOL)acceptsFirstResponder {
    return YES;
}

- (void)updateTrackingAreas {
    [super updateTrackingAreas];
    for (NSTrackingArea *area in [self trackingAreas]) {
        [self removeTrackingArea:area];
    }
    NSTrackingArea *area = [[NSTrackingArea alloc]
        initWithRect:[self bounds]
             options:(NSTrackingMouseMoved | NSTrackingActiveInKeyWindow |
                      NSTrackingInVisibleRect)
               owner:self
            userInfo:nil];
    [self addTrackingArea:area];
}

- (void)drawRect:(NSRect)dirtyRect {
    (void)dirtyRect;
    if (pixels == NULL || pixel_width < 1 || pixel_height < 1) {
        return;
    }
    CGColorSpaceRef space = CGColorSpaceCreateDeviceRGB();
    CGDataProviderRef provider = CGDataProviderCreateWithData(
        NULL, pixels, (size_t)pixel_width * (size_t)pixel_height * 4, NULL);
    CGImageRef image = CGImageCreate(
        (size_t)pixel_width, (size_t)pixel_height, 8, 32,
        (size_t)pixel_width * 4, space,
        (CGBitmapInfo)(kCGImageAlphaNoneSkipFirst |
                       kCGBitmapByteOrder32Little),
        provider, NULL, false, kCGRenderingIntentDefault);
    CGContextRef context = [[NSGraphicsContext currentContext] CGContext];
    CGContextSaveGState(context);
    CGContextTranslateCTM(context, 0, [self bounds].size.height);
    CGContextScaleCTM(context, 1.0, -1.0);
    CGContextDrawImage(context,
                       CGRectMake(0, 0, (CGFloat)pixel_width,
                                  (CGFloat)pixel_height),
                       image);
    CGContextRestoreGState(context);
    CGImageRelease(image);
    CGDataProviderRelease(provider);
    CGColorSpaceRelease(space);
}

- (NSPoint)top_left_point:(NSEvent *)event {
    NSPoint point = [self convertPoint:[event locationInWindow] fromView:nil];
    point.y = [self bounds].size.height - point.y;
    return point;
}

- (void)mouseMoved:(NSEvent *)event {
    NSPoint point = [self top_left_point:event];
    push_event(owner, POLYGUI_EVENT_MOVE, (int)point.x, (int)point.y, 0, 0, 0);
}

- (void)mouseDragged:(NSEvent *)event {
    [self mouseMoved:event];
}

- (void)mouseDown:(NSEvent *)event {
    NSPoint point = [self top_left_point:event];
    push_event(owner, POLYGUI_EVENT_DOWN, (int)point.x, (int)point.y, 1, 0, 0);
}

- (void)mouseUp:(NSEvent *)event {
    NSPoint point = [self top_left_point:event];
    push_event(owner, POLYGUI_EVENT_UP, (int)point.x, (int)point.y, 1, 0, 0);
}

- (void)keyDown:(NSEvent *)event {
    NSString *characters = [event charactersIgnoringModifiers];
    unichar character = characters.length > 0 ? [characters characterAtIndex:0] : 0;
    int code = 0;
    if (character == 9) {
        code = 9;
    } else if (character == 13) {
        code = 13;
    } else if (character == 32) {
        code = 32;
    } else if (character == 127) {
        code = 8;
    } else if (character == 27) {
        code = 27;
    } else if (character > 0 && character < 128) {
        code = (int)character;
    }
    if (code != 0) {
        push_event(owner, POLYGUI_EVENT_KEY, 0, 0, code, 0, 0);
    } else {
        [super keyDown:event];
    }
}

@end

@interface PGWindowDelegate : NSObject <NSWindowDelegate> {
  @public
    polygui_presenter *owner;
}
@end

@implementation PGWindowDelegate

- (BOOL)windowShouldClose:(id)sender {
    (void)sender;
    owner->close_requested = 1;
    push_event(owner, POLYGUI_EVENT_CLOSE, 0, 0, 0, 0, 0);
    return NO;
}

- (void)windowWillClose:(NSNotification *)notification {
    (void)notification;
    owner->close_requested = 1;
}

@end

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
    presenter->width = width;
    presenter->height = height;
    presenter->buffer =
        (uint32_t *)calloc((size_t)width * (size_t)height, sizeof(uint32_t));
    if (presenter->buffer == NULL) {
        set_error("out of memory for the frame buffer");
        free(presenter);
        return NULL;
    }

    [NSApplication sharedApplication];
    [NSApp setActivationPolicy:NSApplicationActivationPolicyRegular];

    NSRect rectangle = NSMakeRect(0, 0, width, height);
    NSWindow *window = [[NSWindow alloc]
        initWithContentRect:rectangle
                  styleMask:(NSWindowStyleMaskTitled | NSWindowStyleMaskClosable |
                             NSWindowStyleMaskMiniaturizable)
                    backing:NSBackingStoreBuffered
                      defer:NO];
    if (window == nil) {
        set_error("NSWindow creation failed");
        free(presenter->buffer);
        free(presenter);
        return NULL;
    }
    [window setTitle:(title == NULL ? @"Polyglot" : @(title))];
    presenter->window = (void *)CFBridgingRetain(window);

    PGView *view = [[PGView alloc] initWithFrame:rectangle];
    view->owner = presenter;
    view->pixels = presenter->buffer;
    view->pixel_width = width;
    view->pixel_height = height;
    presenter->view = (__bridge void *)view;
    [window setContentView:view];
    [window makeFirstResponder:view];

    PGWindowDelegate *delegate = [[PGWindowDelegate alloc] init];
    delegate->owner = presenter;
    presenter->delegate = (void *)CFBridgingRetain(delegate);
    [window setDelegate:delegate];

    [window makeKeyAndOrderFront:nil];
    [NSApp activateIgnoringOtherApps:YES];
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
        PGView *view = (__bridge PGView *)presenter->view;
        view->pixels = buffer;
        presenter->width = width;
        presenter->height = height;
        view->pixel_width = width;
        view->pixel_height = height;
        [(__bridge NSWindow *)presenter->window
            setContentSize:NSMakeSize(width, height)];
    }
    size_t count = (size_t)width * (size_t)height;
    for (size_t i = 0; i < count; i++) {
        presenter->buffer[i] = pixels[i] & 0x00ffffffu;
    }
    PGView *view = (__bridge PGView *)presenter->view;
    [view setNeedsDisplay:YES];
    [view displayIfNeeded];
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
    NSDate *deadline = timeout_ms < 0
                           ? [NSDate distantFuture]
                           : [NSDate dateWithTimeIntervalSinceNow:(double)timeout_ms / 1000.0];
    NSEvent *native = [NSApp nextEventMatchingMask:NSEventMaskAny
                                         untilDate:deadline
                                            inMode:NSDefaultRunLoopMode
                                           dequeue:YES];
    if (native != nil) {
        [NSApp sendEvent:native];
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
        NSWindow *window = (__bridge NSWindow *)presenter->window;
        [window setDelegate:nil];
        [window close];
        CFRelease(presenter->window);
        presenter->window = NULL;
    }
    if (presenter->delegate != NULL) {
        CFRelease(presenter->delegate);
        presenter->delegate = NULL;
    }
    free(presenter->buffer);
    free(presenter);
}

#endif
