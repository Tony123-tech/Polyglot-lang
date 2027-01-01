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

import contextlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

__all__ = ["FakeBrowser", "install_into_namespace"]


@dataclass
class FakeBrowser:
    """In-memory stand-in for one browser process."""

    #: `selector -> element text`, in the order they were inserted.
    elements: dict[str, str] = field(default_factory=dict)
    #: Whether `open` was asked for with an unhandled prompt policy.
    unhandled_prompt: str = ""
    #: `selector -> texts`, one handle per entry, for the batch lookup.
    groups: dict[str, list[str]] = field(default_factory=dict)
    #: Text per handle allocated by the batch lookup.
    group_texts: dict[int, str] = field(default_factory=dict)
    #: `"<parent handle>:<selector>" -> texts`, for the element-scoped lookup.
    children: dict[str, list[str]] = field(default_factory=dict)
    #: `host path -> selector -> texts`, for lookups inside open shadow roots.
    shadow_children: dict[str, dict[str, list[str]]] = field(default_factory=dict)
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
    #: Capability list reported by `capabilities`.
    capabilities: str = (
        "selector_strategies,cookies,local_storage,session_storage,window_rect,"
        "element_state,hover,double_click,submit,alerts,frames,windows,"
        "select,file_upload,actions,waits,element_screenshot,css_value,property"
    )
    #: Cookies by name, and the two web storages.
    cookies: dict[str, str] = field(default_factory=dict)
    local_storage: dict[str, str] = field(default_factory=dict)
    session_storage: dict[str, str] = field(default_factory=dict)
    #: Window geometry and how often maximize was asked for.
    window_rect: list[int] = field(default_factory=lambda: [0, 0, 1280, 720])
    maximize_calls: int = 0
    #: Element-state overrides keyed by handle; defaults are true/true/false/div.
    displayed: dict[int, bool] = field(default_factory=dict)
    enabled: dict[int, bool] = field(default_factory=dict)
    selected: dict[int, bool] = field(default_factory=dict)
    tags: dict[int, str] = field(default_factory=dict)
    rects: dict[int, list[int]] = field(default_factory=dict)
    #: Element interactions in order.
    hovered: list[int] = field(default_factory=list)
    double_clicked: list[int] = field(default_factory=list)
    submitted: list[int] = field(default_factory=list)
    #: Alert text and the actions taken on it.
    alert_text: str = "fake alert"
    alert_actions: list[str] = field(default_factory=list)
    #: Frame count, switches and context resets.
    frame_total: int = 0
    frames_switched: list[int] = field(default_factory=list)
    default_content_calls: int = 0
    parent_frame_calls: int = 0
    #: Open window ids, the current one, switches and new tabs.
    window_ids: list[str] = field(default_factory=lambda: ["win-1"])
    current_window_id: str = "win-1"
    window_switches: list[str] = field(default_factory=list)
    new_tabs: list[str] = field(default_factory=list)
    close_window_calls: int = 0
    next_window: int = 1
    #: Option labels and values per select element handle.
    option_texts: dict[int, list[str]] = field(default_factory=dict)
    option_values: dict[int, list[str]] = field(default_factory=dict)
    #: Selected option indices per select handle, and whether it is multiple.
    selected_indices: dict[int, list[int]] = field(default_factory=dict)
    multiple_select: dict[int, bool] = field(default_factory=dict)
    select_actions: list[tuple[int, str, str]] = field(default_factory=list)
    #: Uploaded paths, drag-and-drop pairs, right clicks and mouse holds.
    uploaded: list[tuple[int, str]] = field(default_factory=list)
    dragged: list[tuple[int, int]] = field(default_factory=list)
    right_clicked: list[int] = field(default_factory=list)
    held: list[int] = field(default_factory=list)
    keys_down: list[str] = field(default_factory=list)
    keys_up: list[str] = field(default_factory=list)
    #: Wait requests, each with the timeout in milliseconds.
    wait_urls: list[tuple[str, int]] = field(default_factory=list)
    wait_titles: list[tuple[str, int]] = field(default_factory=list)
    wait_clickable: list[tuple[int, int]] = field(default_factory=list)
    wait_stale: list[tuple[int, int]] = field(default_factory=list)
    #: CSS values and DOM properties keyed by selector, then by name.
    styles: dict[str, dict[str, str]] = field(default_factory=dict)
    properties: dict[str, dict[str, str]] = field(default_factory=dict)
    #: Bytes returned by `element_screenshot`.
    element_png: bytes = b"\x89PNG\r\n\x1a\nfake-element"
    #: Extra cookie fields set by `add_cookie_full`.
    cookie_details: dict[str, dict[str, Any]] = field(default_factory=dict)
    #: Condition waits (`handle, selector, condition, timeout_ms`).
    wait_conditions: list[tuple[int, str, str, int]] = field(default_factory=list)
    #: `wait_any_css` calls (`selectors, timeout_ms`).
    wait_any: list[tuple[list[str], int]] = field(default_factory=list)
    #: `wait_for_count` calls (`selector, expected_count, timeout_ms`).
    wait_counts: list[tuple[str, int, int]] = field(default_factory=list)
    #: Element text waits (`handle, fragment, timeout_ms`).
    wait_texts: list[tuple[int, str, int]] = field(default_factory=list)
    #: Exact URL and title waits (`wanted, timeout_ms`).
    wait_url_equals: list[tuple[str, int]] = field(default_factory=list)
    wait_title_equals: list[tuple[str, int]] = field(default_factory=list)
    #: Runtime timeout changes (`which, milliseconds`).
    timeouts: list[tuple[str, int]] = field(default_factory=list)
    #: Async script calls (`script, args, timeout_ms`) and their results.
    async_scripts: list[tuple[str, list[str], int]] = field(default_factory=list)
    async_results: dict[str, str] = field(default_factory=dict)
    #: Element handles for which `is_stale` answers true.
    stale_handles: set[int] = field(default_factory=set)
    #: Whether `alert_is_present` answers true.
    alert_present: bool = True
    #: Paths passed to the file-writing seams.
    screenshot_files: list[str] = field(default_factory=list)
    pdf_files: list[str] = field(default_factory=list)
    download_dirs: list[str] = field(default_factory=list)
    #: `drag_and_drop_by_offset` calls (`source, x, y`).
    drags_by_offset: list[tuple[int, int, int]] = field(default_factory=list)
    #: CDP commands with their raw parameter JSON (`command, params_json`).
    cdp_calls: list[tuple[str, str]] = field(default_factory=list)
    #: Log lines returned by `get_log`, as `level<TAB>message` text.
    logs: list[str] = field(default_factory=lambda: ["INFO\tbrowser"])
    #: Action trace for `recent_actions`.
    trace: list[str] = field(default_factory=list)
    #: Script bridge calls and element-scoped script calls.
    js_element_calls: list[tuple[int, str, list[str]]] = field(default_factory=list)
    js_typed_calls: list[tuple[int, str, list[Any]]] = field(default_factory=list)
    js_element_typed_calls: list[tuple[int, str, list[Any]]] = field(
        default_factory=list
    )
    #: Accessibility data keyed by selector.
    a11y_roles: dict[str, str] = field(default_factory=dict)
    a11y_names: dict[str, str] = field(default_factory=dict)
    aria_lines: list[str] = field(default_factory=list)
    #: Element handles released, singly and in bulk.
    released: list[int] = field(default_factory=list)
    released_all: list[int] = field(default_factory=list)
    #: Navigation-aware clicks and the url they land on.
    nav_clicks: list[int] = field(default_factory=list)
    next_click_url: str = "http://fake/navigated"
    navigate_on_click: bool = True
    #: Private file writes (`write_private`).
    private_files: list[str] = field(default_factory=list)
    #: Multi-file uploads (`upload_files`).
    upload_groups: list[tuple[int, list[str]]] = field(default_factory=list)
    #: Frame path segments and named switches.
    frame_path: list[str] = field(default_factory=list)
    named_frames_switched: list[str] = field(default_factory=list)
    #: Blocked url pattern lists.
    blocked_urls: list[list[str]] = field(default_factory=list)
    #: Actionability overrides keyed by element handle.
    actionability: dict[int, dict[str, Any]] = field(default_factory=dict)
    #: Directory listings: path -> queued listings; the last repeats.
    dir_listings: dict[str, list[list[str]]] = field(default_factory=dict)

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
            "back",
            "forward",
            "refresh",
            "current_url",
            "find",
            "find_all",
            "find_in",
            "find_all_in",
            "capabilities",
            "get_cookies",
            "add_cookie",
            "delete_cookie",
            "delete_all_cookies",
            "get_storage",
            "set_storage",
            "remove_storage",
            "window_rect",
            "set_window_rect",
            "maximize_window",
            "element_is_displayed",
            "element_is_enabled",
            "element_is_selected",
            "element_tag_name",
            "element_rect",
            "hover",
            "double_click",
            "submit",
            "alert_text",
            "alert_accept",
            "alert_dismiss",
            "alert_send_keys",
            "frame_count",
            "switch_frame",
            "default_content",
            "parent_frame",
            "window_handles",
            "current_window",
            "switch_window",
            "new_tab",
            "close_window",
            "select_action",
            "select_options",
            "select_is_multiple",
            "upload",
            "drag_and_drop",
            "right_click",
            "click_and_hold",
            "context_click",
            "move_to_element",
            "move_by_offset",
            "switch_frame_by_element",
            "shadow_root",
            "shadow_root_all",
            "pause",
            "key_down",
            "key_up",
            "wait_url",
            "wait_title",
            "wait_clickable",
            "wait_stale",
            "css_value",
            "get_property",
            "element_screenshot",
            "add_cookie_full",
            "wait_css_condition",
            "wait_any_css",
            "wait_count",
            "wait_text",
            "wait_url_equals",
            "wait_title_equals",
            "set_timeout",
            "execute_async_js",
            "get_attributes",
            "find_by_text",
            "find_all_by_text",
            "drag_and_drop_offset",
            "screenshot_to_file",
            "element_screenshot_to_file",
            "execute_cdp",
            "print_pdf",
            "set_download_dir",
            "element_is_stale",
            "alert_present",
            "capabilities_detailed",
            "get_log",
            "log_types",
            "clear_console_log",
            "screenshot_base64",
            "get_pdf",
            "execute_js_element",
            "execute_js_typed",
            "execute_js_element_typed",
            "find_by_text_exact",
            "find_all_by_text_exact",
            "find_by_text_matches",
            "find_all_by_text_matches",
            "accessible_name",
            "aria_role",
            "aria_snapshot",
            "release",
            "release_all",
            "click_and_wait_navigation",
            "add_cookie_same_site",
            "write_private",
            "upload_files",
            "frame_depth",
            "frame_path",
            "restore_frame_path",
            "switch_frame_name",
            "recent_actions",
            "block_urls",
            "actionability",
            "find_by_text_matches_in",
            "find_all_by_text_matches_in",
            "list_dir",
        }:
            raise ValueError(f"unsupported seam operation {operation!r}")
        self.faults.append((operation, kind))

    def _take_fault(self, operation: str) -> str | None:
        for index, (queued, kind) in enumerate(self.faults):
            if queued == operation:
                self.faults.pop(index)
                return kind
        return None


def _descendant_texts(
    fake: FakeBrowser, parent: int, selector: str
) -> tuple[list[str] | None, str]:
    """Texts and the child path for a lookup inside an element or shadow root."""
    parent_selector = fake.handle_selectors.get(parent, "")
    if parent_selector.startswith("shadow:"):
        host_path = parent_selector[len("shadow:") :]
        texts = fake.shadow_children.get(host_path, {}).get(selector)
        return texts, f"{host_path} >>> {selector}"
    return fake.children.get(f"{parent}:{selector}"), selector


def install_into_namespace(namespace: dict[str, Any], fake: FakeBrowser) -> None:
    """Replace the nine ``__selenium_*`` seams in a compiled namespace."""
    result = namespace["_Result"]

    def ok(value=None):
        return result.from_ok(value)

    def err(kind: str, detail: str):
        return result.from_err(f"{kind}: {detail}")

    def note(label: str):
        fake.trace.append(str(label)[:300])

    def open_browser(
        kind,
        headless,
        width,
        height,
        timeout_ms,
        proxy,
        user_agent,
        download_dir,
        args,
        page_load_strategy,
        implicit_wait_ms,
        strict_file_interactability,
        insecure_certs=False,
        incognito=False,
        language="",
        binary_path="",
        debugger_address="",
        disable_images=False,
        profile="",
        mobile_device="",
        unhandled_prompt="",
    ):
        fake.unhandled_prompt = str(unhandled_prompt or "")
        fake.calls.append(
            (
                "open",
                kind,
                headless,
                width,
                height,
                timeout_ms,
                proxy,
                user_agent,
                download_dir,
                list(args),
                page_load_strategy,
                implicit_wait_ms,
                strict_file_interactability,
            )
        )
        fault = fake._take_fault("open")
        if fault is not None:
            return err(fault, f"{kind} refused to start")
        note(f"open {kind}")
        return ok(1)

    def goto(handle, url):
        fake.calls.append(("goto", handle, url))
        fault = fake._take_fault("goto")
        if fault is not None:
            return err(fault, f"{url} did not load")
        if url in fake.unreachable:
            return err("navigation", f"{url} is unreachable")
        fake.visited.append(url)
        note(f"goto {url}")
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
        texts, child_selector = _descendant_texts(fake, element, selector)
        if not texts:
            return err("timeout", f"no descendant matched {selector!r}")
        handles = []
        for text in texts:
            fake.group_next += 1
            element_handle = 1000 + fake.group_next
            fake.group_texts[element_handle] = text
            fake.handle_selectors[element_handle] = child_selector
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
        note(f"js {str(script)[:60]}")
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
        note("click")
        return ok(None)

    def send_keys(element, text):
        fake.calls.append(("send_keys", element, text))
        fault = fake._take_fault("send_keys")
        if fault is not None:
            return err(fault, "send_keys refused")
        fake.typed.append(text)
        note(f"send_keys {len(str(text))} chars")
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

    def back(handle):
        fake.calls.append(("back", handle))
        fault = fake._take_fault("back")
        if fault is not None:
            return err(fault, "back refused")
        return ok(None)

    def forward(handle):
        fake.calls.append(("forward", handle))
        fault = fake._take_fault("forward")
        if fault is not None:
            return err(fault, "forward refused")
        return ok(None)

    def refresh(handle):
        fake.calls.append(("refresh", handle))
        fault = fake._take_fault("refresh")
        if fault is not None:
            return err(fault, "refresh refused")
        return ok(None)

    def current_url(handle):
        fake.calls.append(("current_url", handle))
        fault = fake._take_fault("current_url")
        if fault is not None:
            return err(fault, "current url refused")
        return ok(fake.visited[-1] if fake.visited else "")

    def _a11y_match(selector, strategy, value):
        key = str(strategy).strip().lower()
        if key == "role":
            return fake.a11y_roles.get(selector, "") == str(value)
        if key == "label":
            return fake.a11y_names.get(selector, "") == str(value)
        if key == "role_name":
            parts = str(value).split("\t", 1)
            role = parts[0]
            name = parts[1] if len(parts) > 1 else ""
            return (
                fake.a11y_roles.get(selector, "") == role
                and fake.a11y_names.get(selector, "") == name
            )
        return False

    def find(handle, strategy, value, timeout_ms):
        fake.calls.append(("find", handle, strategy, value, timeout_ms))
        fault = fake._take_fault("find")
        if fault is not None:
            return err(fault, f"no element matched {value!r}")
        if str(strategy).strip().lower() in {"role", "role_name", "label"}:
            matches = [
                selector
                for selector in fake.elements
                if _a11y_match(selector, strategy, value)
            ]
            if matches:
                value = matches[0]
        if value not in fake.elements:
            return err("timeout", f"no element matched {value!r}")
        element_handle = 100 + list(fake.elements).index(value)
        fake.handle_selectors[element_handle] = value
        note(f"find {strategy} {value}")
        return ok(element_handle)

    def find_all(handle, strategy, value, timeout_ms):
        fake.calls.append(("find_all", handle, strategy, value, timeout_ms))
        fault = fake._take_fault("find_all")
        if fault is not None:
            return err(fault, f"no element matched {value!r}")
        if str(strategy).strip().lower() in {"role", "role_name", "label"}:
            matches = [
                selector
                for selector in fake.elements
                if _a11y_match(selector, strategy, value)
            ]
            if matches:
                handles = []
                for selector in matches:
                    fake.group_next += 1
                    element_handle = 1000 + fake.group_next
                    fake.group_texts[element_handle] = fake.elements[selector]
                    fake.handle_selectors[element_handle] = selector
                    handles.append(element_handle)
                return ok(handles)
        texts = fake.groups.get(value)
        if not texts:
            return err("timeout", f"no element matched {value!r}")
        handles = []
        for text in texts:
            fake.group_next += 1
            element_handle = 1000 + fake.group_next
            fake.group_texts[element_handle] = text
            fake.handle_selectors[element_handle] = value
            handles.append(element_handle)
        return ok(handles)

    def find_in(element, strategy, value, timeout_ms):
        fake.calls.append(("find_in", element, strategy, value, timeout_ms))
        fault = fake._take_fault("find_in")
        if fault is not None:
            return err(fault, f"no descendant matched {value!r}")
        texts, child_selector = _descendant_texts(fake, element, value)
        if not texts:
            return err("timeout", f"no descendant matched {value!r}")
        fake.group_next += 1
        element_handle = 1000 + fake.group_next
        fake.group_texts[element_handle] = texts[0]
        fake.handle_selectors[element_handle] = child_selector
        return ok(element_handle)

    def find_all_in(element, strategy, value, timeout_ms):
        fake.calls.append(("find_all_in", element, strategy, value, timeout_ms))
        fault = fake._take_fault("find_all_in")
        if fault is not None:
            return err(fault, f"no descendant matched {value!r}")
        texts, child_selector = _descendant_texts(fake, element, value)
        if not texts:
            return err("timeout", f"no descendant matched {value!r}")
        handles = []
        for text in texts:
            fake.group_next += 1
            element_handle = 1000 + fake.group_next
            fake.group_texts[element_handle] = text
            fake.handle_selectors[element_handle] = child_selector
            handles.append(element_handle)
        return ok(handles)

    def capabilities(handle):
        fake.calls.append(("capabilities", handle))
        fault = fake._take_fault("capabilities")
        if fault is not None:
            return err(fault, "capabilities refused")
        return ok(fake.capabilities)

    def _esc(text):
        return (
            str(text)
            .replace("\\", "\\\\")
            .replace("\t", "\\t")
            .replace("\n", "\\n")
            .replace("\r", "\\r")
        )

    def get_cookies(handle):
        fake.calls.append(("get_cookies", handle))
        fault = fake._take_fault("get_cookies")
        if fault is not None:
            return err(fault, "cookies refused")
        lines = []
        for name, value in fake.cookies.items():
            meta = fake.cookie_details.get(name, {})
            lines.append(
                "\t".join(
                    _esc(field)
                    for field in [
                        name,
                        value,
                        str(meta.get("domain", "")),
                        str(meta.get("path", "")),
                        "true" if meta.get("secure", False) else "false",
                        "true" if meta.get("http_only", False) else "false",
                        str(int(meta.get("expiry", 0))),
                        str(meta.get("same_site", "")),
                    ]
                )
            )
        return ok("\n".join(lines))

    def add_cookie(handle, name, value):
        fake.calls.append(("add_cookie", handle, name, value))
        fault = fake._take_fault("add_cookie")
        if fault is not None:
            return err(fault, "add cookie refused")
        fake.cookies[name] = value
        fake.cookie_details[name] = {
            "domain": "",
            "path": "/",
            "secure": False,
            "http_only": False,
            "expiry": 0,
        }
        return ok(None)

    def add_cookie_full(
        handle, name, value, domain, path, secure, http_only, expiry_sec
    ):
        fake.calls.append(
            (
                "add_cookie_full",
                handle,
                name,
                value,
                domain,
                path,
                secure,
                http_only,
                expiry_sec,
            )
        )
        fault = fake._take_fault("add_cookie_full")
        if fault is not None:
            return err(fault, "add cookie refused")
        fake.cookies[name] = value
        fake.cookie_details[name] = {
            "domain": domain,
            "path": path,
            "secure": secure,
            "http_only": http_only,
            "expiry": expiry_sec,
        }
        return ok(None)

    def add_cookie_same_site(
        handle, name, value, domain, path, secure, http_only, expiry_sec, same_site
    ):
        fake.calls.append(
            (
                "add_cookie_same_site",
                handle,
                name,
                value,
                domain,
                path,
                secure,
                http_only,
                expiry_sec,
                same_site,
            )
        )
        fault = fake._take_fault("add_cookie_same_site")
        if fault is not None:
            return err(fault, "add cookie refused")
        fake.cookies[name] = value
        fake.cookie_details[name] = {
            "domain": domain,
            "path": path,
            "secure": secure,
            "http_only": http_only,
            "expiry": expiry_sec,
            "same_site": same_site,
        }
        return ok(None)

    def delete_cookie(handle, name):
        fake.calls.append(("delete_cookie", handle, name))
        fault = fake._take_fault("delete_cookie")
        if fault is not None:
            return err(fault, "delete cookie refused")
        fake.cookies.pop(name, None)
        fake.cookie_details.pop(name, None)
        return ok(None)

    def delete_all_cookies(handle):
        fake.calls.append(("delete_all_cookies", handle))
        fault = fake._take_fault("delete_all_cookies")
        if fault is not None:
            return err(fault, "delete cookies refused")
        fake.cookies.clear()
        fake.cookie_details.clear()
        return ok(None)

    def _storage(area):
        return fake.local_storage if area == "local" else fake.session_storage

    def get_storage(handle, area, key):
        fake.calls.append(("get_storage", handle, area, key))
        fault = fake._take_fault("get_storage")
        if fault is not None:
            return err(fault, "storage refused")
        store = _storage(area)
        if key not in store:
            return err("element", f"no storage entry named {key!r}")
        return ok(store[key])

    def set_storage(handle, area, key, value):
        fake.calls.append(("set_storage", handle, area, key, value))
        fault = fake._take_fault("set_storage")
        if fault is not None:
            return err(fault, "storage refused")
        _storage(area)[key] = value
        return ok(None)

    def remove_storage(handle, area, key):
        fake.calls.append(("remove_storage", handle, area, key))
        fault = fake._take_fault("remove_storage")
        if fault is not None:
            return err(fault, "storage refused")
        _storage(area).pop(key, None)
        return ok(None)

    def window_rect(handle):
        fake.calls.append(("window_rect", handle))
        fault = fake._take_fault("window_rect")
        if fault is not None:
            return err(fault, "window rect refused")
        return ok(list(fake.window_rect))

    def set_window_rect(handle, x, y, width, height):
        fake.calls.append(("set_window_rect", handle, x, y, width, height))
        fault = fake._take_fault("set_window_rect")
        if fault is not None:
            return err(fault, "set window rect refused")
        fake.window_rect = [int(x), int(y), int(width), int(height)]
        return ok(None)

    def maximize_window(handle):
        fake.calls.append(("maximize_window", handle))
        fault = fake._take_fault("maximize_window")
        if fault is not None:
            return err(fault, "maximize refused")
        fake.maximize_calls += 1
        return ok(None)

    def element_is_displayed(element):
        fake.calls.append(("element_is_displayed", element))
        fault = fake._take_fault("element_is_displayed")
        if fault is not None:
            return err(fault, "displayed refused")
        return ok(fake.displayed.get(element, True))

    def element_is_enabled(element):
        fake.calls.append(("element_is_enabled", element))
        fault = fake._take_fault("element_is_enabled")
        if fault is not None:
            return err(fault, "enabled refused")
        return ok(fake.enabled.get(element, True))

    def element_is_selected(element):
        fake.calls.append(("element_is_selected", element))
        fault = fake._take_fault("element_is_selected")
        if fault is not None:
            return err(fault, "selected refused")
        return ok(fake.selected.get(element, False))

    def element_tag_name(element):
        fake.calls.append(("element_tag_name", element))
        fault = fake._take_fault("element_tag_name")
        if fault is not None:
            return err(fault, "tag refused")
        return ok(fake.tags.get(element, "div"))

    def element_rect(element):
        fake.calls.append(("element_rect", element))
        fault = fake._take_fault("element_rect")
        if fault is not None:
            return err(fault, "rect refused")
        return ok(list(fake.rects.get(element, [0, 0, 10, 10])))

    def hover(element):
        fake.calls.append(("hover", element))
        fault = fake._take_fault("hover")
        if fault is not None:
            return err(fault, "hover refused")
        fake.hovered.append(element)
        return ok(None)

    def double_click(element):
        fake.calls.append(("double_click", element))
        fault = fake._take_fault("double_click")
        if fault is not None:
            return err(fault, "double click refused")
        fake.double_clicked.append(element)
        return ok(None)

    def submit(element):
        fake.calls.append(("submit", element))
        fault = fake._take_fault("submit")
        if fault is not None:
            return err(fault, "submit refused")
        fake.submitted.append(element)
        return ok(None)

    def alert_text(handle):
        fake.calls.append(("alert_text", handle))
        fault = fake._take_fault("alert_text")
        if fault is not None:
            return err(fault, "alert refused")
        return ok(fake.alert_text)

    def alert_accept(handle):
        fake.calls.append(("alert_accept", handle))
        fault = fake._take_fault("alert_accept")
        if fault is not None:
            return err(fault, "alert refused")
        fake.alert_actions.append("accept")
        return ok(None)

    def alert_dismiss(handle):
        fake.calls.append(("alert_dismiss", handle))
        fault = fake._take_fault("alert_dismiss")
        if fault is not None:
            return err(fault, "alert refused")
        fake.alert_actions.append("dismiss")
        return ok(None)

    def alert_send_keys(handle, text):
        fake.calls.append(("alert_send_keys", handle, text))
        fault = fake._take_fault("alert_send_keys")
        if fault is not None:
            return err(fault, "alert refused")
        fake.alert_actions.append(f"send:{text}")
        return ok(None)

    def frame_count(handle):
        fake.calls.append(("frame_count", handle))
        fault = fake._take_fault("frame_count")
        if fault is not None:
            return err(fault, "frames refused")
        return ok(fake.frame_total)

    def switch_frame(handle, index):
        fake.calls.append(("switch_frame", handle, index))
        fault = fake._take_fault("switch_frame")
        if fault is not None:
            return err(fault, "switch frame refused")
        fake.frames_switched.append(index)
        fake.frame_path.append(f"i:{int(index)}")
        note(f"switch_frame {int(index)}")
        return ok(index)

    def switch_frame_by_element(handle, element):
        fake.calls.append(("switch_frame_by_element", handle, element))
        fault = fake._take_fault("switch_frame_by_element")
        if fault is not None:
            return err(fault, "switch frame refused")
        fake.frame_path.append("i:0")
        return ok(0)

    def switch_frame_name(handle, name):
        fake.calls.append(("switch_frame_name", handle, name))
        fault = fake._take_fault("switch_frame_name")
        if fault is not None:
            return err(fault, "switch frame refused")
        if not str(name).strip():
            return err("invalid", "the frame name is empty")
        fake.named_frames_switched.append(str(name))
        fake.frame_path.append(f"n:{name}")
        note(f"switch_frame_name {name}")
        return ok(len(fake.frame_path))

    def frame_depth(handle):
        fake.calls.append(("frame_depth", handle))
        fault = fake._take_fault("frame_depth")
        if fault is not None:
            return err(fault, "frame depth refused")
        return ok(len(fake.frame_path))

    def frame_path(handle):
        fake.calls.append(("frame_path", handle))
        fault = fake._take_fault("frame_path")
        if fault is not None:
            return err(fault, "frame path refused")
        return ok("\n".join(fake.frame_path))

    def restore_frame_path(handle, path):
        fake.calls.append(("restore_frame_path", handle, path))
        fault = fake._take_fault("restore_frame_path")
        if fault is not None:
            return err(fault, "restore frame path refused")
        segments = [part.strip() for part in str(path).split("\n") if part.strip()]
        for part in segments:
            if part.startswith("i:"):
                try:
                    if int(part[2:]) < 0:
                        raise ValueError
                except ValueError:
                    return err("invalid", f"the frame path is invalid: {part!r}")
            elif part.startswith("n:"):
                if not part[2:]:
                    return err("invalid", f"the frame path is invalid: {part!r}")
            else:
                return err("invalid", f"the frame path is invalid: {part!r}")
        fake.frame_path = list(segments)
        fake.default_content_calls += 1
        fake.frames_switched.extend(
            int(part[2:]) for part in segments if part.startswith("i:")
        )
        fake.named_frames_switched.extend(
            part[2:] for part in segments if part.startswith("n:")
        )
        note(f"restore_frame_path {len(segments)}")
        return ok(len(fake.frame_path))

    def default_content(handle):
        fake.calls.append(("default_content", handle))
        fault = fake._take_fault("default_content")
        if fault is not None:
            return err(fault, "default content refused")
        fake.default_content_calls += 1
        fake.frame_path = []
        return ok(None)

    def parent_frame(handle):
        fake.calls.append(("parent_frame", handle))
        fault = fake._take_fault("parent_frame")
        if fault is not None:
            return err(fault, "parent frame refused")
        fake.parent_frame_calls += 1
        if fake.frame_path:
            fake.frame_path.pop()
        return ok(None)

    def window_handles(handle):
        fake.calls.append(("window_handles", handle))
        fault = fake._take_fault("window_handles")
        if fault is not None:
            return err(fault, "window handles refused")
        return ok("\n".join(fake.window_ids))

    def current_window(handle):
        fake.calls.append(("current_window", handle))
        fault = fake._take_fault("current_window")
        if fault is not None:
            return err(fault, "current window refused")
        return ok(fake.current_window_id)

    def switch_window(handle, window_handle):
        fake.calls.append(("switch_window", handle, window_handle))
        fault = fake._take_fault("switch_window")
        if fault is not None:
            return err(fault, "switch window refused")
        if window_handle not in fake.window_ids:
            return err("element", f"no window {window_handle!r}")
        fake.current_window_id = window_handle
        fake.window_switches.append(window_handle)
        return ok(None)

    def new_tab(handle, url):
        fake.calls.append(("new_tab", handle, url))
        fault = fake._take_fault("new_tab")
        if fault is not None:
            return err(fault, "new tab refused")
        fake.next_window += 1
        window_id = f"win-{fake.next_window}"
        fake.window_ids.append(window_id)
        fake.current_window_id = window_id
        fake.new_tabs.append(url)
        fake.frame_path = []
        if url:
            fake.visited.append(url)
        note(f"new_tab {url}")
        return ok(window_id)

    def close_window(handle):
        fake.calls.append(("close_window", handle))
        fault = fake._take_fault("close_window")
        if fault is not None:
            return err(fault, "close window refused")
        fake.close_window_calls += 1
        if fake.current_window_id in fake.window_ids and len(fake.window_ids) > 1:
            fake.window_ids.remove(fake.current_window_id)
            fake.current_window_id = fake.window_ids[-1]
        return ok(None)

    def select_action(element, action, value):
        fake.calls.append(("select_action", element, action, value))
        fault = fake._take_fault("select_action")
        if fault is not None:
            return err(fault, f"select {action} refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        texts = fake.option_texts.get(element, [])
        values = fake.option_values.get(element, [])
        multiple = fake.multiple_select.get(element, False)
        selected = list(fake.selected_indices.get(element, []))
        action_name = str(action)
        if action_name == "deselect_all":
            fake.selected_indices[element] = []
            fake.select_actions.append((element, action_name, ""))
            return ok(None)
        target = -1
        if action_name in {"select_by_visible_text", "deselect_by_visible_text"}:
            for index, text in enumerate(texts):
                if text == value:
                    target = index
        elif action_name in {"select_by_value", "deselect_by_value"}:
            for index, item in enumerate(values):
                if item == value:
                    target = index
        elif action_name in {"select_by_index", "deselect_by_index"}:
            target = int(value)
        else:
            return err("invalid", f"unknown select action {action!r}")
        if target < 0 or target >= len(texts):
            return err("element", f"no option matches {value!r}")
        if action_name.startswith("select_"):
            if not multiple:
                selected = []
            if target not in selected:
                selected.append(target)
        else:
            if target in selected:
                selected.remove(target)
        fake.selected_indices[element] = selected
        fake.select_actions.append((element, action_name, value))
        return ok(None)

    def select_options(element, which):
        fake.calls.append(("select_options", element, which))
        fault = fake._take_fault("select_options")
        if fault is not None:
            return err(fault, "select options refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        texts = fake.option_texts.get(element, [])
        values = fake.option_values.get(element, [])
        selected = list(fake.selected_indices.get(element, []))
        kind = str(which)
        if kind == "all_texts":
            return ok(list(texts))
        if kind == "all_values":
            return ok(list(values))
        if kind == "selected_texts":
            return ok([texts[index] for index in selected if index < len(texts)])
        if kind == "selected_values":
            return ok([values[index] for index in selected if index < len(values)])
        return err("invalid", f"unknown option list {which!r}")

    def select_is_multiple(element):
        fake.calls.append(("select_is_multiple", element))
        fault = fake._take_fault("select_is_multiple")
        if fault is not None:
            return err(fault, "select multiple refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        return ok(fake.multiple_select.get(element, False))

    def upload(element, path):
        fake.calls.append(("upload", element, path))
        fault = fake._take_fault("upload")
        if fault is not None:
            return err(fault, "upload refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        fake.uploaded.append((element, path))
        return ok(None)

    def drag_and_drop(source, target):
        fake.calls.append(("drag_and_drop", source, target))
        fault = fake._take_fault("drag_and_drop")
        if fault is not None:
            return err(fault, "drag and drop refused")
        if source not in fake.handle_selectors or target not in fake.handle_selectors:
            return err("detached", "no open element for drag and drop")
        fake.dragged.append((source, target))
        return ok(None)

    def right_click(element):
        fake.calls.append(("right_click", element))
        fault = fake._take_fault("right_click")
        if fault is not None:
            return err(fault, "right click refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        fake.right_clicked.append(element)
        return ok(None)

    def click_and_hold(element):
        fake.calls.append(("click_and_hold", element))
        fault = fake._take_fault("click_and_hold")
        if fault is not None:
            return err(fault, "click and hold refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        fake.held.append(element)
        return ok(None)

    def context_click(element):
        fake.calls.append(("context_click", element))
        fault = fake._take_fault("context_click")
        if fault is not None:
            return err(fault, "context click refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        fake.right_clicked.append(element)
        return ok(None)

    def move_to_element(element):
        fake.calls.append(("move_to_element", element))
        fault = fake._take_fault("move_to_element")
        if fault is not None:
            return err(fault, "move to refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        return ok(None)

    def move_by_offset(handle, x, y):
        fake.calls.append(("move_by_offset", handle, x, y))
        fault = fake._take_fault("move_by_offset")
        if fault is not None:
            return err(fault, "move by offset refused")
        return ok(None)

    def pause(handle, milliseconds):
        fake.calls.append(("pause", handle, milliseconds))
        fault = fake._take_fault("pause")
        if fault is not None:
            return err(fault, "pause refused")
        return ok(None)

    def key_down(handle, key):
        fake.calls.append(("key_down", handle, key))
        fault = fake._take_fault("key_down")
        if fault is not None:
            return err(fault, "key down refused")
        fake.keys_down.append(key)
        return ok(None)

    def key_up(handle, key):
        fake.calls.append(("key_up", handle, key))
        fault = fake._take_fault("key_up")
        if fault is not None:
            return err(fault, "key up refused")
        fake.keys_up.append(key)
        return ok(None)

    def wait_url(handle, fragment, timeout_ms):
        fake.calls.append(("wait_url", handle, fragment, timeout_ms))
        fault = fake._take_fault("wait_url")
        if fault is not None:
            return err(fault, f"the url did not contain {fragment!r}")
        fake.wait_urls.append((fragment, timeout_ms))
        return ok(None)

    def wait_title(handle, fragment, timeout_ms):
        fake.calls.append(("wait_title", handle, fragment, timeout_ms))
        fault = fake._take_fault("wait_title")
        if fault is not None:
            return err(fault, f"the title did not contain {fragment!r}")
        fake.wait_titles.append((fragment, timeout_ms))
        return ok(None)

    def wait_clickable(element, timeout_ms):
        fake.calls.append(("wait_clickable", element, timeout_ms))
        fault = fake._take_fault("wait_clickable")
        if fault is not None:
            return err(fault, "the element did not become clickable")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        fake.wait_clickable.append((element, timeout_ms))
        return ok(None)

    def wait_stale(element, timeout_ms):
        fake.calls.append(("wait_stale", element, timeout_ms))
        fault = fake._take_fault("wait_stale")
        if fault is not None:
            return err(fault, "the element was still present")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        fake.wait_stale.append((element, timeout_ms))
        return ok(None)

    def css_value(element, name):
        fake.calls.append(("css_value", element, name))
        fault = fake._take_fault("css_value")
        if fault is not None:
            return err(fault, f"{name} is not available")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        table = fake.styles.get(fake.handle_selectors[element], {})
        if name not in table:
            return err("element", f"{name} is not a css property of this element")
        return ok(table[name])

    def get_property(element, name):
        fake.calls.append(("get_property", element, name))
        fault = fake._take_fault("get_property")
        if fault is not None:
            return err(fault, f"{name} is not available")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        table = fake.properties.get(fake.handle_selectors[element], {})
        if name not in table:
            return err("element", f"{name} is not a property of this element")
        return ok(table[name])

    def element_screenshot(element):
        fake.calls.append(("element_screenshot", element))
        fault = fake._take_fault("element_screenshot")
        if fault is not None:
            return err(fault, "screenshot refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        return ok(list(fake.element_png))

    def element_screenshot_to_file(element, path):
        fake.calls.append(("element_screenshot_to_file", element, path))
        fault = fake._take_fault("element_screenshot_to_file")
        if fault is not None:
            return err(fault, "screenshot refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        return ok(None)

    def is_closed(handle):
        fake.calls.append(("is_closed", handle))
        return ok(False)

    def quit_all():
        fake.calls.append(("quit_all",))
        return ok(None)

    def execute_cdp(handle, command, params_json=""):
        fake.calls.append(("execute_cdp", handle, command))
        fake.cdp_calls.append((command, params_json))
        fault = fake._take_fault("execute_cdp")
        if fault is not None:
            return err(fault, "cdp refused")
        return ok("{}")

    def _handle_text(element):
        if element in fake.group_texts:
            return fake.group_texts[element]
        index = element - 100
        for position, value in enumerate(fake.elements.values()):
            if position == index:
                return value
        return None

    def wait_css_condition(handle, selector, condition, timeout_ms):
        fake.calls.append(
            ("wait_css_condition", handle, selector, condition, timeout_ms)
        )
        fault = fake._take_fault("wait_css_condition")
        if fault is not None:
            return err(fault, f"no {condition} element matched {selector!r}")
        if selector not in fake.elements:
            return err("timeout", f"no element matched {selector!r}")
        element_handle = 100 + list(fake.elements).index(selector)
        fake.handle_selectors[element_handle] = selector
        fake.wait_conditions.append((element_handle, selector, condition, timeout_ms))
        return ok(element_handle)

    def wait_any_css(handle, selectors, timeout_ms):
        wanted = [item for item in str(selectors).split("\n") if item]
        fake.calls.append(("wait_any_css", handle, wanted, timeout_ms))
        fault = fake._take_fault("wait_any_css")
        if fault is not None:
            return err(fault, "none of the selectors appeared")
        matched = None
        for item in wanted:
            if item in fake.elements:
                matched = item
                break
        if matched is None:
            return err("timeout", "none of the selectors appeared")
        element_handle = 100 + list(fake.elements).index(matched)
        fake.handle_selectors[element_handle] = matched
        fake.wait_any.append((wanted, timeout_ms))
        return ok(f"{matched}\n{element_handle}")

    def wait_count(handle, selector, expected_count, timeout_ms):
        fake.calls.append(("wait_count", handle, selector, expected_count, timeout_ms))
        fault = fake._take_fault("wait_count")
        if fault is not None:
            return err(fault, f"fewer than {expected_count} matched {selector!r}")
        texts = fake.groups.get(selector, [])
        if len(texts) < int(expected_count):
            return err("timeout", f"fewer than {expected_count} matched {selector!r}")
        handles = []
        for text in texts:
            fake.group_next += 1
            element_handle = 1000 + fake.group_next
            fake.group_texts[element_handle] = text
            fake.handle_selectors[element_handle] = selector
            handles.append(element_handle)
        fake.wait_counts.append((selector, int(expected_count), timeout_ms))
        return ok(handles)

    def wait_text(element, fragment, timeout_ms):
        fake.calls.append(("wait_text", element, fragment, timeout_ms))
        fault = fake._take_fault("wait_text")
        if fault is not None:
            return err(fault, f"text never contained {fragment!r}")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        current = _handle_text(element)
        if current is None or fragment not in current:
            return err("timeout", f"text never contained {fragment!r}")
        fake.wait_texts.append((element, fragment, timeout_ms))
        return ok(None)

    def wait_url_equals(handle, url, timeout_ms):
        fake.calls.append(("wait_url_equals", handle, url, timeout_ms))
        fault = fake._take_fault("wait_url_equals")
        if fault is not None:
            return err(fault, f"the url was not {url!r}")
        current = fake.visited[-1] if fake.visited else ""
        if current != url:
            return err("timeout", f"the url was not {url!r}")
        fake.wait_url_equals.append((url, timeout_ms))
        return ok(None)

    def wait_title_equals(handle, title, timeout_ms):
        fake.calls.append(("wait_title_equals", handle, title, timeout_ms))
        fault = fake._take_fault("wait_title_equals")
        if fault is not None:
            return err(fault, f"the title was not {title!r}")
        if fake.title != title:
            return err("timeout", f"the title was not {title!r}")
        fake.wait_title_equals.append((title, timeout_ms))
        return ok(None)

    def set_timeout(handle, which, milliseconds):
        fake.calls.append(("set_timeout", handle, which, milliseconds))
        fault = fake._take_fault("set_timeout")
        if fault is not None:
            return err(fault, f"could not set the {which} timeout")
        fake.timeouts.append((str(which), int(milliseconds)))
        return ok(None)

    def execute_async_js(handle, script, args, timeout_ms):
        fake.calls.append(("execute_async_js", handle, script, list(args), timeout_ms))
        fault = fake._take_fault("execute_async_js")
        if fault is not None:
            return err(fault, "the async script failed")
        fake.async_scripts.append((script, list(args), timeout_ms))
        if script in fake.async_results:
            return ok(fake.async_results[script])
        return ok("")

    def get_attributes(element):
        fake.calls.append(("get_attributes", element))
        fault = fake._take_fault("get_attributes")
        if fault is not None:
            return err(fault, "attributes refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        table = fake.attrs.get(fake.handle_selectors[element], {})
        lines = [f"{name}\t{value}" for name, value in table.items()]
        return ok("\n".join(lines))

    def find_by_text(handle, text, timeout_ms):
        fake.calls.append(("find_by_text", handle, text, timeout_ms))
        fault = fake._take_fault("find_by_text")
        if fault is not None:
            return err(fault, f"no element text contained {text!r}")
        matches = [
            (selector, body) for selector, body in fake.elements.items() if text in body
        ]
        if not matches:
            return err("timeout", f"no element text contained {text!r}")
        selector, _body = matches[0]
        element_handle = 100 + list(fake.elements).index(selector)
        fake.handle_selectors[element_handle] = selector
        return ok(element_handle)

    def find_all_by_text(handle, text, timeout_ms):
        fake.calls.append(("find_all_by_text", handle, text, timeout_ms))
        fault = fake._take_fault("find_all_by_text")
        if fault is not None:
            return err(fault, f"no element text contained {text!r}")
        matches = [
            (selector, body) for selector, body in fake.elements.items() if text in body
        ]
        if not matches:
            return err("timeout", f"no element text contained {text!r}")
        handles = []
        for selector, body in matches:
            fake.group_next += 1
            element_handle = 1000 + fake.group_next
            fake.group_texts[element_handle] = body
            fake.handle_selectors[element_handle] = selector
            handles.append(element_handle)
        return ok(handles)

    def drag_and_drop_offset(source, x, y):
        fake.calls.append(("drag_and_drop_offset", source, x, y))
        fault = fake._take_fault("drag_and_drop_offset")
        if fault is not None:
            return err(fault, "drag by offset refused")
        if source not in fake.handle_selectors:
            return err("detached", "no open element for drag and drop")
        fake.drags_by_offset.append((source, int(x), int(y)))
        return ok(None)

    def screenshot_to_file(handle, path):
        fake.calls.append(("screenshot_to_file", handle, path))
        fault = fake._take_fault("screenshot_to_file")
        if fault is not None:
            return err(fault, f"could not write {path!r}")
        fake.screenshot_files.append(str(path))
        return ok(None)

    def print_pdf(handle, path):
        fake.calls.append(("print_pdf", handle, path))
        fault = fake._take_fault("print_pdf")
        if fault is not None:
            return err(fault, f"could not print {path!r}")
        fake.pdf_files.append(str(path))
        return ok(None)

    def set_download_dir(handle, path):
        fake.calls.append(("set_download_dir", handle, path))
        fault = fake._take_fault("set_download_dir")
        if fault is not None:
            return err(fault, "set download dir refused")
        fake.download_dirs.append(str(path))
        return ok(None)

    def element_is_stale(element):
        fake.calls.append(("element_is_stale", element))
        fault = fake._take_fault("element_is_stale")
        if fault is not None:
            return err(fault, "stale check refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        return ok(element in fake.stale_handles)

    def alert_present(handle):
        fake.calls.append(("alert_present", handle))
        fault = fake._take_fault("alert_present")
        if fault is not None:
            return err(fault, "alert state refused")
        return ok(fake.alert_present)

    def capabilities_detailed(handle):
        fake.calls.append(("capabilities_detailed", handle))
        fault = fake._take_fault("capabilities_detailed")
        if fault is not None:
            return err(fault, "capabilities refused")
        lines = [
            f"{item.strip()}\ttrue"
            for item in fake.capabilities.split(",")
            if item.strip()
        ]
        return ok("\n".join(lines))

    def screenshot_base64(handle):
        fake.calls.append(("screenshot_base64", handle))
        fault = fake._take_fault("screenshot_base64")
        if fault is not None:
            return err(fault, "screenshot refused")
        return ok("iVBORw0KGgo=")

    def get_pdf(handle):
        fake.calls.append(("get_pdf", handle))
        fault = fake._take_fault("get_pdf")
        if fault is not None:
            return err(fault, "pdf refused")
        return ok([1, 2, 3])

    def log_types(handle):
        fake.calls.append(("log_types", handle))
        fault = fake._take_fault("log_types")
        if fault is not None:
            return err(fault, "log types refused")
        return ok(list(getattr(fake, "log_types", ["browser"])))

    def get_log(handle, log_type):
        fake.calls.append(("get_log", handle, log_type))
        fault = fake._take_fault("get_log")
        if fault is not None:
            return err(fault, "log refused")
        return ok(list(getattr(fake, "logs", [f"INFO\t{log_type}"])))

    def clear_console_log(handle):
        fake.calls.append(("clear_console_log", handle))
        fault = fake._take_fault("clear_console_log")
        if fault is not None:
            return err(fault, "clear log refused")
        return ok(None)

    def network_conditions(handle):
        fake.calls.append(("network_conditions", handle))
        fault = fake._take_fault("network_conditions")
        if fault is not None:
            return err(fault, "network conditions refused")
        return ok(["false", "0", "0", "0"])

    def set_network_conditions(handle, offline, latency, download, upload):
        fake.calls.append(
            ("set_network_conditions", handle, offline, latency, download, upload)
        )
        fault = fake._take_fault("set_network_conditions")
        if fault is not None:
            return err(fault, "network conditions refused")
        return ok(None)

    def storage_keys(handle, area):
        fake.calls.append(("storage_keys", handle, area))
        fault = fake._take_fault("storage_keys")
        if fault is not None:
            return err(fault, "storage keys refused")
        store = fake.local_storage if area == "local" else fake.session_storage
        return ok(list(store.keys()))

    def clear_storage(handle, area):
        fake.calls.append(("clear_storage", handle, area))
        fault = fake._take_fault("clear_storage")
        if fault is not None:
            return err(fault, "storage clear refused")
        store = fake.local_storage if area == "local" else fake.session_storage
        store.clear()
        return ok(None)

    def storage_contains(handle, area, key):
        fake.calls.append(("storage_contains", handle, area, key))
        fault = fake._take_fault("storage_contains")
        if fault is not None:
            return err(fault, "storage contains refused")
        store = fake.local_storage if area == "local" else fake.session_storage
        return ok(key in store)

    def storage_size(handle, area):
        fake.calls.append(("storage_size", handle, area))
        fault = fake._take_fault("storage_size")
        if fault is not None:
            return err(fault, "storage size refused")
        store = fake.local_storage if area == "local" else fake.session_storage
        return ok(len(store))

    def storage_all(handle, area):
        fake.calls.append(("storage_all", handle, area))
        fault = fake._take_fault("storage_all")
        if fault is not None:
            return err(fault, "storage all refused")
        store = fake.local_storage if area == "local" else fake.session_storage
        return ok([f"{k}\t{v}" for k, v in store.items()])

    def active_element(handle):
        fake.calls.append(("active_element", handle))
        fault = fake._take_fault("active_element")
        if fault is not None:
            return err(fault, "active element refused")
        # reuse first element handle
        if fake.elements:
            selector = next(iter(fake.elements))
            eh = 100 + list(fake.elements).index(selector)
            fake.handle_selectors[eh] = selector
            return ok(eh)
        return err("element", "no active element")

    def shadow_root(handle, element):
        fake.calls.append(("shadow_root", handle, element))
        fault = fake._take_fault("shadow_root")
        if fault is not None:
            return err(fault, "shadow root refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        fake.group_next += 1
        eh = 1000 + fake.group_next
        fake.group_texts[eh] = "shadow"
        host = fake.handle_selectors.get(element, "")
        fake.handle_selectors[eh] = f"shadow:{host}"
        return ok(eh)

    def shadow_root_all(handle, element):
        fake.calls.append(("shadow_root_all", handle, element))
        fault = fake._take_fault("shadow_root_all")
        if fault is not None:
            return err(fault, "shadow root refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        fake.group_next += 1
        eh = 1000 + fake.group_next
        fake.group_texts[eh] = "shadow"
        host = fake.handle_selectors.get(element, "")
        fake.handle_selectors[eh] = f"shadow:{host}"
        return ok([eh])

    def execute_js_element(element, script, args):
        args = list(args or [])
        fake.calls.append(("execute_js_element", element, script, list(args)))
        fault = fake._take_fault("execute_js_element")
        if fault is not None:
            return err(fault, "the script failed")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        if not str(script).strip():
            return err("invalid", "the script is empty")
        cleaned = [str(item) for item in (args or [])]
        fake.js_element_calls.append((element, str(script), cleaned))
        note(f"js_element {str(script)[:60]}")
        return ok(fake.scripts.get(script, ""))

    def execute_js_typed(handle, script, args_json):
        fake.calls.append(("execute_js_typed", handle, script, args_json))
        fault = fake._take_fault("execute_js_typed")
        if fault is not None:
            return err(fault, "the script failed")
        if not str(script).strip():
            return err("invalid", "the script is empty")
        try:
            typed = json.loads(str(args_json)) if str(args_json).strip() else []
        except (json.JSONDecodeError, TypeError, ValueError):
            return err("invalid", "the script arguments are not valid JSON")
        if not isinstance(typed, list):
            return err("invalid", "the script arguments must be a JSON array")
        fake.js_typed_calls.append((handle, str(script), typed))
        note(f"js_typed {str(script)[:60]}")
        return ok(fake.scripts.get(script, ""))

    def execute_js_element_typed(element, script, args_json):
        fake.calls.append(("execute_js_element_typed", element, script, args_json))
        fault = fake._take_fault("execute_js_element_typed")
        if fault is not None:
            return err(fault, "the script failed")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        if not str(script).strip():
            return err("invalid", "the script is empty")
        try:
            typed = json.loads(str(args_json)) if str(args_json).strip() else []
        except (json.JSONDecodeError, TypeError, ValueError):
            return err("invalid", "the script arguments are not valid JSON")
        if not isinstance(typed, list):
            return err("invalid", "the script arguments must be a JSON array")
        fake.js_element_typed_calls.append((element, str(script), typed))
        note(f"js_element_typed {str(script)[:60]}")
        return ok(fake.scripts.get(script, ""))

    def _find_text(handle, text, timeout_ms, all_elements, exact, pattern):
        fault = fake._take_fault(
            ("find_by_text_matches" if pattern else "find_by_text_exact")
            if not all_elements
            else ("find_all_by_text_matches" if pattern else "find_all_by_text_exact")
        )
        if fault is not None:
            return err(fault, f"no element matched {text!r}")
        if pattern:
            try:
                matcher = re.compile(str(text))
            except re.error as failure:
                return err(
                    "invalid", f"{text!r} is not a valid regular expression: {failure}"
                )
            matches = [
                (sel, body)
                for sel, body in fake.elements.items()
                if matcher.search(body)
            ]
        elif exact:
            matches = [
                (sel, body)
                for sel, body in fake.elements.items()
                if body.strip() == str(text).strip()
            ]
        else:
            matches = [
                (sel, body) for sel, body in fake.elements.items() if str(text) in body
            ]
        if not matches:
            return err("timeout", f"no element matched {text!r}")
        if all_elements:
            handles = []
            for sel, body in matches:
                fake.group_next += 1
                element_handle = 1000 + fake.group_next
                fake.group_texts[element_handle] = body
                fake.handle_selectors[element_handle] = sel
                handles.append(element_handle)
            return ok(handles)
        sel, _body = matches[0]
        element_handle = 100 + list(fake.elements).index(sel)
        fake.handle_selectors[element_handle] = sel
        return ok(element_handle)

    def find_by_text_exact(handle, text, timeout_ms):
        fake.calls.append(("find_by_text_exact", handle, text, timeout_ms))
        return _find_text(handle, text, timeout_ms, False, True, False)

    def find_all_by_text_exact(handle, text, timeout_ms):
        fake.calls.append(("find_all_by_text_exact", handle, text, timeout_ms))
        return _find_text(handle, text, timeout_ms, True, True, False)

    def find_by_text_matches(handle, pattern, timeout_ms):
        fake.calls.append(("find_by_text_matches", handle, pattern, timeout_ms))
        return _find_text(handle, pattern, timeout_ms, False, False, True)

    def find_all_by_text_matches(handle, pattern, timeout_ms):
        fake.calls.append(("find_all_by_text_matches", handle, pattern, timeout_ms))
        return _find_text(handle, pattern, timeout_ms, True, False, True)

    def _descendant_groups(element):
        parent_selector = fake.handle_selectors.get(element, "")
        groups = []
        if parent_selector.startswith("shadow:"):
            host_path = parent_selector[len("shadow:") :]
            for selector, texts in fake.shadow_children.get(host_path, {}).items():
                groups.append((f"{host_path} >>> {selector}", selector, texts))
            return groups
        prefix = f"{element}:"
        for key, texts in fake.children.items():
            if key.startswith(prefix):
                selector = key[len(prefix) :]
                groups.append((selector, selector, texts))
        return groups

    def _find_text_in(element, pattern, timeout_ms, all_elements):
        fault = fake._take_fault(
            "find_by_text_matches_in"
            if not all_elements
            else "find_all_by_text_matches_in"
        )
        if fault is not None:
            return err(fault, f"no descendant matched {pattern!r}")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        try:
            matcher = re.compile(str(pattern))
        except re.error as failure:
            return err(
                "invalid", f"{pattern!r} is not a valid regular expression: {failure}"
            )
        matches = []
        for handle_selector, selector, texts in _descendant_groups(element):
            for body in texts:
                if matcher.search(body):
                    matches.append((handle_selector, selector, body))
        if not matches:
            return err("timeout", f"no descendant matched {pattern!r}")
        handles = []
        for handle_selector, selector, body in matches:
            fake.group_next += 1
            element_handle = 1000 + fake.group_next
            fake.group_texts[element_handle] = body
            fake.handle_selectors[element_handle] = handle_selector
            handles.append(element_handle)
            if not all_elements:
                break
        if all_elements:
            return ok(handles)
        return ok(handles[0])

    def find_by_text_matches_in(element, pattern, timeout_ms):
        fake.calls.append(("find_by_text_matches_in", element, pattern, timeout_ms))
        return _find_text_in(element, pattern, timeout_ms, False)

    def find_all_by_text_matches_in(element, pattern, timeout_ms):
        fake.calls.append(("find_all_by_text_matches_in", element, pattern, timeout_ms))
        return _find_text_in(element, pattern, timeout_ms, True)

    def actionability(element):
        fake.calls.append(("actionability", element))
        fault = fake._take_fault("actionability")
        if fault is not None:
            return err(fault, "actionability refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        meta = fake.actionability.get(element, {})
        visible = bool(meta.get("visible", fake.displayed.get(element, True)))
        in_viewport = bool(meta.get("in_viewport", True))
        enabled = bool(meta.get("enabled", fake.enabled.get(element, True)))
        covered = bool(meta.get("covered", False))
        covering = str(meta.get("covering", ""))
        reason = str(meta.get("reason", ""))
        return ok(
            "\t".join(
                [
                    "true" if visible else "false",
                    "true" if in_viewport else "false",
                    "true" if enabled else "false",
                    "true" if covered else "false",
                    covering,
                    reason,
                ]
            )
        )

    def list_dir(handle, path):
        fake.calls.append(("list_dir", handle, path))
        fault = fake._take_fault("list_dir")
        if fault is not None:
            return err(fault, "list directory refused")
        key = str(path)
        queued = fake.dir_listings.get(key)
        if queued:
            if len(queued) > 1:
                names = queued.pop(0)
            else:
                names = queued[0]
            return ok(list(names))
        target = Path(key)
        if target.is_dir():
            return ok(sorted(item.name for item in target.iterdir()))
        return ok([])

    def accessible_name(element):
        fake.calls.append(("accessible_name", element))
        fault = fake._take_fault("accessible_name")
        if fault is not None:
            return err(fault, "accessibility refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        return ok(fake.a11y_names.get(fake.handle_selectors[element], ""))

    def aria_role(element):
        fake.calls.append(("aria_role", element))
        fault = fake._take_fault("aria_role")
        if fault is not None:
            return err(fault, "accessibility refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        return ok(fake.a11y_roles.get(fake.handle_selectors[element], ""))

    def aria_snapshot(handle):
        fake.calls.append(("aria_snapshot", handle))
        fault = fake._take_fault("aria_snapshot")
        if fault is not None:
            return err(fault, "aria snapshot refused")
        return ok(json.dumps(list(fake.aria_lines)))

    def release(element):
        fake.calls.append(("release", element))
        fault = fake._take_fault("release")
        if fault is not None:
            return err(fault, "release refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        fake.handle_selectors.pop(element, None)
        fake.group_texts.pop(element, None)
        fake.released.append(element)
        return ok(None)

    def release_all(handle):
        fake.calls.append(("release_all", handle))
        fault = fake._take_fault("release_all")
        if fault is not None:
            return err(fault, "release refused")
        fake.handle_selectors.clear()
        fake.group_texts.clear()
        fake.released_all.append(handle)
        note("release_all")
        return ok(None)

    def click_and_wait_navigation(element, timeout_ms):
        fake.calls.append(("click_and_wait_navigation", element, timeout_ms))
        fault = fake._take_fault("click_and_wait_navigation")
        if fault is not None:
            return err(fault, "click refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        if int(timeout_ms) <= 0:
            return err("invalid", "the timeout must be positive")
        fake.clicked.append(element)
        fake.nav_clicks.append(element)
        if not fake.navigate_on_click:
            return err("timeout", "the url did not change")
        fake.visited.append(fake.next_click_url)
        note("click_and_wait_navigation")
        return ok(None)

    def write_private(path, text):
        fake.calls.append(("write_private", path, text))
        fault = fake._take_fault("write_private")
        if fault is not None:
            return err(fault, "write private file refused")
        cleaned = str(path).strip()
        if not cleaned:
            return err("invalid", "the path is empty")
        target = Path(cleaned)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(str(text), encoding="utf-8")
        with contextlib.suppress(OSError):
            target.chmod(0o600)
        fake.private_files.append(cleaned)
        return ok(None)

    def upload_files(element, paths):
        fake.calls.append(("upload_files", element, list(paths)))
        fault = fake._take_fault("upload_files")
        if fault is not None:
            return err(fault, "upload refused")
        if element not in fake.handle_selectors:
            return err("detached", f"no open element for handle {element}")
        cleaned = [str(item).strip() for item in (paths or [])]
        if not cleaned or any(not item for item in cleaned):
            return err("invalid", "the upload path list is empty")
        for item in cleaned:
            fake.uploaded.append((element, item))
        fake.upload_groups.append((element, cleaned))
        note(f"upload_files {len(cleaned)}")
        return ok(None)

    def recent_actions(handle, limit):
        fake.calls.append(("recent_actions", handle, limit))
        fault = fake._take_fault("recent_actions")
        if fault is not None:
            return err(fault, "recent actions refused")
        lines = list(fake.trace)
        if int(limit) > 0:
            lines = lines[-int(limit) :]
        return ok(lines)

    def block_urls(handle, patterns):
        fake.calls.append(("block_urls", handle, patterns))
        fault = fake._take_fault("block_urls")
        if fault is not None:
            return err(fault, "block urls refused")
        cleaned = [str(item).strip() for item in (patterns or []) if str(item).strip()]
        if not cleaned:
            return err("invalid", "the url pattern list is empty")
        fake.blocked_urls.append(list(cleaned))
        note(f"block_urls {len(cleaned)}")
        return ok(None)

    namespace["__selenium_screenshot_base64"] = screenshot_base64
    namespace["__selenium_execute_js_element"] = execute_js_element
    namespace["__selenium_execute_js_typed"] = execute_js_typed
    namespace["__selenium_execute_js_element_typed"] = execute_js_element_typed
    namespace["__selenium_find_by_text_exact"] = find_by_text_exact
    namespace["__selenium_find_all_by_text_exact"] = find_all_by_text_exact
    namespace["__selenium_find_by_text_matches"] = find_by_text_matches
    namespace["__selenium_find_all_by_text_matches"] = find_all_by_text_matches
    namespace["__selenium_accessible_name"] = accessible_name
    namespace["__selenium_aria_role"] = aria_role
    namespace["__selenium_aria_snapshot"] = aria_snapshot
    namespace["__selenium_release"] = release
    namespace["__selenium_release_all"] = release_all
    namespace["__selenium_click_and_wait_navigation"] = click_and_wait_navigation
    namespace["__selenium_add_cookie_same_site"] = add_cookie_same_site
    namespace["__selenium_write_private"] = write_private
    namespace["__selenium_upload_files"] = upload_files
    namespace["__selenium_frame_depth"] = frame_depth
    namespace["__selenium_frame_path"] = frame_path
    namespace["__selenium_restore_frame_path"] = restore_frame_path
    namespace["__selenium_switch_frame_name"] = switch_frame_name
    namespace["__selenium_recent_actions"] = recent_actions
    namespace["__selenium_block_urls"] = block_urls
    namespace["__selenium_actionability"] = actionability
    namespace["__selenium_find_by_text_matches_in"] = find_by_text_matches_in
    namespace["__selenium_find_all_by_text_matches_in"] = find_all_by_text_matches_in
    namespace["__selenium_list_dir"] = list_dir
    namespace["__selenium_get_pdf"] = get_pdf
    namespace["__selenium_log_types"] = log_types
    namespace["__selenium_get_log"] = get_log
    namespace["__selenium_clear_console_log"] = clear_console_log
    namespace["__selenium_network_conditions"] = network_conditions
    namespace["__selenium_set_network_conditions"] = set_network_conditions
    namespace["__selenium_storage_keys"] = storage_keys
    namespace["__selenium_clear_storage"] = clear_storage
    namespace["__selenium_storage_contains"] = storage_contains
    namespace["__selenium_storage_size"] = storage_size
    namespace["__selenium_storage_all"] = storage_all
    namespace["__selenium_active_element"] = active_element
    namespace["__selenium_shadow_root"] = shadow_root
    namespace["__selenium_shadow_root_all"] = shadow_root_all

    namespace["__selenium_wait_css_condition"] = wait_css_condition
    namespace["__selenium_wait_any_css"] = wait_any_css
    namespace["__selenium_wait_count"] = wait_count
    namespace["__selenium_wait_text"] = wait_text
    namespace["__selenium_wait_url_equals"] = wait_url_equals
    namespace["__selenium_wait_title_equals"] = wait_title_equals
    namespace["__selenium_set_timeout"] = set_timeout
    namespace["__selenium_execute_async_js"] = execute_async_js
    namespace["__selenium_get_attributes"] = get_attributes
    namespace["__selenium_find_by_text"] = find_by_text
    namespace["__selenium_find_all_by_text"] = find_all_by_text
    namespace["__selenium_drag_and_drop_offset"] = drag_and_drop_offset
    namespace["__selenium_screenshot_to_file"] = screenshot_to_file
    namespace["__selenium_print_pdf"] = print_pdf
    namespace["__selenium_set_download_dir"] = set_download_dir
    namespace["__selenium_element_is_stale"] = element_is_stale
    namespace["__selenium_alert_present"] = alert_present
    namespace["__selenium_capabilities_detailed"] = capabilities_detailed
    namespace["__selenium_select"] = select_action
    namespace["__selenium_select_options"] = select_options
    namespace["__selenium_select_is_multiple"] = select_is_multiple
    namespace["__selenium_upload"] = upload
    namespace["__selenium_drag_and_drop"] = drag_and_drop
    namespace["__selenium_right_click"] = right_click
    namespace["__selenium_click_and_hold"] = click_and_hold
    namespace["__selenium_context_click"] = context_click
    namespace["__selenium_move_to_element"] = move_to_element
    namespace["__selenium_move_by_offset"] = move_by_offset
    namespace["__selenium_pause"] = pause
    namespace["__selenium_key_down"] = key_down
    namespace["__selenium_key_up"] = key_up
    namespace["__selenium_wait_url"] = wait_url
    namespace["__selenium_wait_title"] = wait_title
    namespace["__selenium_wait_clickable"] = wait_clickable
    namespace["__selenium_wait_stale"] = wait_stale
    namespace["__selenium_css_value"] = css_value
    namespace["__selenium_get_property"] = get_property
    namespace["__selenium_element_screenshot"] = element_screenshot
    namespace["__selenium_element_screenshot_to_file"] = element_screenshot_to_file
    namespace["__selenium_is_closed"] = is_closed
    namespace["__selenium_quit_all"] = quit_all
    namespace["__selenium_execute_cdp"] = execute_cdp
    namespace["__selenium_add_cookie_full"] = add_cookie_full
    namespace["__selenium_back"] = back
    namespace["__selenium_forward"] = forward
    namespace["__selenium_refresh"] = refresh
    namespace["__selenium_current_url"] = current_url
    namespace["__selenium_find"] = find
    namespace["__selenium_find_all"] = find_all
    namespace["__selenium_find_in"] = find_in
    namespace["__selenium_find_all_in"] = find_all_in
    namespace["__selenium_capabilities"] = capabilities
    namespace["__selenium_get_cookies"] = get_cookies
    namespace["__selenium_add_cookie"] = add_cookie
    namespace["__selenium_delete_cookie"] = delete_cookie
    namespace["__selenium_delete_all_cookies"] = delete_all_cookies
    namespace["__selenium_get_storage"] = get_storage
    namespace["__selenium_set_storage"] = set_storage
    namespace["__selenium_remove_storage"] = remove_storage
    namespace["__selenium_window_rect"] = window_rect
    namespace["__selenium_set_window_rect"] = set_window_rect
    namespace["__selenium_maximize_window"] = maximize_window
    namespace["__selenium_element_is_displayed"] = element_is_displayed
    namespace["__selenium_element_is_enabled"] = element_is_enabled
    namespace["__selenium_element_is_selected"] = element_is_selected
    namespace["__selenium_element_tag_name"] = element_tag_name
    namespace["__selenium_element_rect"] = element_rect
    namespace["__selenium_hover"] = hover
    namespace["__selenium_double_click"] = double_click
    namespace["__selenium_submit"] = submit
    namespace["__selenium_alert_text"] = alert_text
    namespace["__selenium_alert_accept"] = alert_accept
    namespace["__selenium_alert_dismiss"] = alert_dismiss
    namespace["__selenium_alert_send_keys"] = alert_send_keys
    namespace["__selenium_frame_count"] = frame_count
    namespace["__selenium_switch_frame"] = switch_frame
    namespace["__selenium_switch_frame_by_element"] = switch_frame_by_element
    namespace["__selenium_default_content"] = default_content
    namespace["__selenium_parent_frame"] = parent_frame
    namespace["__selenium_window_handles"] = window_handles
    namespace["__selenium_current_window"] = current_window
    namespace["__selenium_switch_window"] = switch_window
    namespace["__selenium_new_tab"] = new_tab
    namespace["__selenium_close_window"] = close_window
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
