"""A fake browser seam for ``std:selenium``.

The real seam in ``backends/python/translator.py`` starts a browser process. A
test that needs one would be a test that fails on a machine without Chrome, so
the module's whole contract is expressed against this seam instead: `open` hands
back a handle, `goto` records a url, `wait_css` either finds a selector or times
out, and the element verbs act on whatever `wait_css` produced.

The fake is deliberately not clever. It keeps a page of text per url, a text per
selector, and a list of calls, so a test asserts on what the module *asked for*
rather than on a browser's behaviour. Faults are queued per operation, which is
how the error paths get covered without a real driver: a queued ``open`` fault
must come back as the launched-browser failure, and a queued selector that was
never inserted must come back as ``timeout``.

Nothing here imports ``selenium``: the fake is the reason the test suite runs on
a machine where the package is absent.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

__all__ = ["FakeBrowser", "install_into_namespace"]


@dataclass
class FakeBrowser:
    """In-memory stand-in for one browser process."""

    #: `selector -> element text`, in the order they were inserted.
    elements: dict[str, str] = field(default_factory=dict)
    #: `selector -> texts`, one handle per entry, for the batch lookup.
    groups: dict[str, list[str]] = field(default_factory=dict)
    #: Text per handle allocated by the batch lookup.
    group_texts: dict[int, str] = field(default_factory=dict)
    #: `"<parent handle>:<selector>" -> texts`, for the element-scoped lookup.
    children: dict[str, list[str]] = field(default_factory=dict)
    #: How many batch handles have been handed out.
    group_next: int = 0
    #: `handle -> selector`, so an attribute can be looked up per element.
    handle_selectors: dict[int, str] = field(default_factory=dict)
    #: `selector -> {attribute: value}` for `get_attr`.
    attrs: dict[str, dict[str, str]] = field(default_factory=dict)
    #: The document title, and the document's reported ready state.
    title: str = "fake page"
    #: `script -> result`, returned by `execute_js`.
    scripts: dict[str, str] = field(default_factory=dict)
    #: Scripts the page ran, with their arguments.
    ran_scripts: list[tuple[str, list[str]]] = field(default_factory=list)
    #: `(x, y)` pairs `scroll_to` was asked for.
    scrolls: list[tuple[int, int]] = field(default_factory=list)
    #: Element handles scrolled into view, and cleared, in order.
    scrolled_into_view: list[int] = field(default_factory=list)
    cleared: list[int] = field(default_factory=list)
    #: Timeouts `wait_ready` was asked for, in milliseconds.
    ready_waits: list[int] = field(default_factory=list)
    #: `url -> page source` returned by `get_html`.
    pages: dict[str, str] = field(default_factory=dict)
    #: Bytes returned by `screenshot_png`.
    png: bytes = b"\x89PNG\r\n\x1a\nfake"
    #: `(operation, kind)` pairs consumed in order; `kind` is a seam error kind.
    faults: list[tuple[str, str]] = field(default_factory=list)
    #: Every call the module made, as `(operation, *args)`.
    calls: list[tuple[Any, ...]] = field(default_factory=list)
    #: Typed text per element handle, in order.
    typed: list[str] = field(default_factory=list)
    #: Clicked element handles, in order.
    clicked: list[int] = field(default_factory=list)
    #: Urls `goto` was asked for, in order.
    visited: list[str] = field(default_factory=list)
    #: Which urls the fake refuses to load; `goto` fails as `navigation`.
    unreachable: set[str] = field(default_factory=set)
    #: Whether `close` was called, and how many times.
    close_calls: int = 0

    # -- fault plumbing ---------------------------------------------------

    def queue_fault(self, operation: str, kind: str) -> None:
        """Make the next `operation` fail with `kind`."""
        if operation not in {
            "open",
            "goto",
            "wait_css",
            "query_all_css",
            "query_all_css_in",
            "get_attr",
            "execute_js",
            "get_title",
            "scroll_to",
            "scroll_into_view",
            "clear",
            "wait_ready",
            "click",
            "send_keys",
            "text",
            "html",
            "screenshot",
            "quit",
        }:
            raise ValueError(f"unsupported seam operation {operation!r}")
        self.faults.append((operation, kind))

    def _take_fault(self, operation: str) -> str | None:
        for index, (queued, kind) in enumerate(self.faults):
            if queued == operation:
                self.faults.pop(index)
                return kind
        return None


def install_into_namespace(namespace: dict[str, Any], fake: FakeBrowser) -> None:
    """Replace the nine ``__selenium_*`` seams in a compiled namespace."""
    result = namespace["_Result"]

    def ok(value=None):
        return result.from_ok(value)

    def err(kind: str, detail: str):
        return result.from_err(f"{kind}: {detail}")

    def open_browser(kind, headless, width, height, timeout_ms, proxy):
        fake.calls.append(("open", kind, headless, width, height, timeout_ms, proxy))
        fault = fake._take_fault("open")
        if fault is not None:
            return err(fault, f"{kind} refused to start")
        return ok(1)

    def goto(handle, url):
        fake.calls.append(("goto", handle, url))
        fault = fake._take_fault("goto")
        if fault is not None:
            return err(fault, f"{url} did not load")
        if url in fake.unreachable:
            return err("navigation", f"{url} is unreachable")
        fake.visited.append(url)
        return ok(None)

    def wait_css(handle, selector, timeout_ms):
        fake.calls.append(("wait_css", handle, selector, timeout_ms))
        fault = fake._take_fault("wait_css")
        if fault is not None:
            return err(fault, f"no element matched {selector!r}")
        if selector not in fake.elements:
            return err("timeout", f"no element matched {selector!r}")
        element_handle = 100 + list(fake.elements).index(selector)
        fake.handle_selectors[element_handle] = selector
        return ok(element_handle)

    def query_all_css(handle, selector, timeout_ms):
        fake.calls.append(("query_all_css", handle, selector, timeout_ms))
        fault = fake._take_fault("query_all_css")
        if fault is not None:
            return err(fault, f"no element matched {selector!r}")
        texts = fake.groups.get(selector)
        if not texts:
            return err("timeout", f"no element matched {selector!r}")
        handles = []
        for text in texts:
            fake.group_next += 1
            element_handle = 1000 + fake.group_next
            fake.group_texts[element_handle] = text
            fake.handle_selectors[element_handle] = selector
            handles.append(element_handle)
        return ok(handles)

    def query_all_css_in(element, selector, timeout_ms):
        fake.calls.append(("query_all_css_in", element, selector, timeout_ms))
        fault = fake._take_fault("query_all_css_in")
        if fault is not None:
            return err(fault, f"no descendant matched {selector!r}")
        texts = fake.children.get(f"{element}:{selector}")
        if not texts:
            return err("timeout", f"no descendant matched {selector!r}")
        handles = []
        for text in texts:
            fake.group_next += 1
            element_handle = 1000 + fake.group_next
            fake.group_texts[element_handle] = text
            fake.handle_selectors[element_handle] = selector
            handles.append(element_handle)
        return ok(handles)

    def get_attr(element, name):
        fake.calls.append(("get_attr", element, name))
        fault = fake._take_fault("get_attr")
        if fault is not None:
            return err(fault, f"{name} is not an attribute of this element")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        table = fake.attrs.get(fake.handle_selectors[element], {})
        if name not in table:
            return err("element", f"{name} is not an attribute of this element")
        return ok(table[name])

    def execute_js(handle, script, args):
        fake.calls.append(("execute_js", handle, script, list(args)))
        fault = fake._take_fault("execute_js")
        if fault is not None:
            return err(fault, "the script failed")
        fake.ran_scripts.append((script, list(args)))
        if script in fake.scripts:
            return ok(fake.scripts[script])
        return ok("")

    def get_title(handle):
        fake.calls.append(("get_title", handle))
        fault = fake._take_fault("get_title")
        if fault is not None:
            return err(fault, "the title is unavailable")
        return ok(fake.title)

    def scroll_to(handle, x, y):
        fake.calls.append(("scroll_to", handle, x, y))
        fault = fake._take_fault("scroll_to")
        if fault is not None:
            return err(fault, "scrolling failed")
        fake.scrolls.append((x, y))
        return ok(None)

    def scroll_into_view(element):
        fake.calls.append(("scroll_into_view", element))
        fault = fake._take_fault("scroll_into_view")
        if fault is not None:
            return err(fault, "scrolling failed")
        fake.scrolled_into_view.append(element)
        return ok(None)

    def clear(element):
        fake.calls.append(("clear", element))
        fault = fake._take_fault("clear")
        if fault is not None:
            return err(fault, "clearing failed")
        fake.cleared.append(element)
        return ok(None)

    def wait_ready(handle, timeout_ms):
        fake.calls.append(("wait_ready", handle, timeout_ms))
        fault = fake._take_fault("wait_ready")
        if fault is not None:
            return err(fault, "the document was still loading")
        fake.ready_waits.append(timeout_ms)
        return ok(None)

    def click(element):
        fake.calls.append(("click", element))
        fault = fake._take_fault("click")
        if fault is not None:
            return err(fault, "click refused")
        fake.clicked.append(element)
        return ok(None)

    def send_keys(element, text):
        fake.calls.append(("send_keys", element, text))
        fault = fake._take_fault("send_keys")
        if fault is not None:
            return err(fault, "send_keys refused")
        fake.typed.append(text)
        return ok(None)

    def text(element):
        fake.calls.append(("text", element))
        fault = fake._take_fault("text")
        if fault is not None:
            return err(fault, "text refused")
        if element in fake.group_texts:
            return ok(fake.group_texts[element])
        index = element - 100
        for position, value in enumerate(fake.elements.values()):
            if position == index:
                return ok(value)
        return err("detached", f"no element for handle {element}")

    def html(handle):
        fake.calls.append(("html", handle))
        fault = fake._take_fault("html")
        if fault is not None:
            return err(fault, "page source refused")
        if fake.visited:
            return ok(fake.pages.get(fake.visited[-1], ""))
        return ok("")

    def screenshot(handle):
        fake.calls.append(("screenshot", handle))
        fault = fake._take_fault("screenshot")
        if fault is not None:
            return err(fault, "screenshot refused")
        return ok(list(fake.png))

    def quit_browser(handle):
        fake.calls.append(("quit", handle))
        fault = fake._take_fault("quit")
        if fault is not None:
            return err(fault, "quit refused")
        fake.close_calls += 1
        return ok(None)

    namespace["__selenium_open"] = open_browser
    namespace["__selenium_goto"] = goto
    namespace["__selenium_wait_css"] = wait_css
    namespace["__selenium_query_all_css"] = query_all_css
    namespace["__selenium_query_all_css_in"] = query_all_css_in
    namespace["__selenium_get_attr"] = get_attr
    namespace["__selenium_execute_js"] = execute_js
    namespace["__selenium_get_title"] = get_title
    namespace["__selenium_scroll_to"] = scroll_to
    namespace["__selenium_scroll_into_view"] = scroll_into_view
    namespace["__selenium_clear"] = clear
    namespace["__selenium_wait_ready"] = wait_ready
    namespace["__selenium_click"] = click
    namespace["__selenium_send_keys"] = send_keys
    namespace["__selenium_text"] = text
    namespace["__selenium_html"] = html
    namespace["__selenium_screenshot"] = screenshot
    namespace["__selenium_quit"] = quit_browser
