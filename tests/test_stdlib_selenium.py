"""Tests for ``std:selenium``, a browser driven through a host seam.

Two halves, and the split is the point of the module:

* the fake half installs ``tools.fault_injection.selenium_seam`` into a compiled
  namespace and asserts what the module *asked* the browser to do — which url,
  which timeout in milliseconds, which element handle — plus every failure path,
  because a fake can refuse on purpose and a real browser cannot;
* the real half runs a program against the true seam. On a machine with no
  ``selenium`` package, or with the package but no driver, opening a browser
  fails as ``not-installed`` or ``launch``; either is an honest, printable
  failure and neither may panic or hang. That test therefore asserts the *kind*
  of failure, not that a browser exists.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from backends.python import translator as translator_module
from backends.python.translator import (
    _Option,
    _selenium_css_attr_literal,
    _selenium_xpath_literal,
    compile_rust,
)
from compiler.core.include_expander import load_program
from tools.fault_injection.selenium_seam import FakeBrowser, install_into_namespace

ROOT = Path(__file__).resolve().parent.parent
STDLIB = ROOT / "stdlib"
SELENIUM_SOURCE = STDLIB / "selenium.poly"

PUBLIC_FUNCTIONS = (
    "error_kind",
    "config",
    "open_browser",
    "open_browser_with",
    "open_with_config",
    "by_css",
    "by_shadow",
    "by_text",
    "by_text_matches",
    "by_role",
    "by_role_name",
    "by_label",
    "redact_cookie",
    "error_info",
    "error_detail",
    "support_level",
    "support_matrix",
    "deadline",
    "deadline_from_ms",
    "retry_policy",
    "inspect_session",
    "browser_pool",
)


@pytest.fixture(scope="module")
def namespace(tmp_path_factory) -> dict:
    work = tmp_path_factory.mktemp("selenium")
    program = work / "probe.poly"
    program.write_text(
        'include!("std:selenium");\nfn main() -> i64 { 0 }\n', encoding="utf-8"
    )
    return compile_rust(load_program(program))


@pytest.fixture()
def fake(namespace) -> FakeBrowser:
    browser = FakeBrowser(
        elements={"#search": "search box", "#go": "go"},
        groups={".item": ["first", "second", "third"]},
        attrs={
            "#search": {"name": "q", "placeholder": "Search"},
            "#go": {"href": "/next"},
        },
        title="Example Domain",
        scripts={"return document.title;": "Example Domain", "return 1 + 1;": "2"},
        pages={"http://example.test/": "<html><body>hello</body></html>"},
    )
    install_into_namespace(namespace, browser)
    return browser


def _open(namespace, kind: str = "chrome"):
    result = namespace["open_browser"](kind)
    assert result.is_ok(), result.unwrap_err()
    return result.unwrap()


def _error(result) -> str:
    assert result.is_err(), f"expected Err, got {result!r}"
    return result.unwrap_err()


# ---------------------------------------------------------------------------
# Source and surface
# ---------------------------------------------------------------------------


def test_source_and_public_functions_exist(namespace) -> None:
    assert SELENIUM_SOURCE.read_text(encoding="utf-8").startswith("// std:selenium")
    for name in PUBLIC_FUNCTIONS:
        assert callable(namespace[name]), name


def test_error_kind_splits_the_kind_off_a_message(namespace) -> None:
    error_kind = namespace["error_kind"]
    assert error_kind("timeout: no element matched '#x' within 15000 ms") == "timeout"
    assert (
        error_kind("not-installed: the selenium package is missing") == "not-installed"
    )
    assert error_kind("no colon here") == "other"
    assert error_kind("") == "other"
    # Only the first separator matters: the detail may contain colons.
    assert error_kind("navigation: http://x: bad") == "navigation"


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------


def test_config_defaults(namespace) -> None:
    config = namespace["config"]("chrome")
    assert config.kind() == "chrome"
    assert config.is_headless() is False
    assert config.timeout() == 15


def test_config_builders_return_a_copy(namespace) -> None:
    base = namespace["config"]("firefox")
    tuned = base.with_headless(True).with_timeout(30)
    assert base.timeout() == 15
    assert base.is_headless() is False
    assert tuned.timeout() == 30
    assert tuned.is_headless() is True
    assert tuned.kind() == "firefox"


def test_config_with_window_and_proxy_reach_the_seam(namespace, fake) -> None:
    config = (
        namespace["config"]("edge").with_window(1600, 900).with_proxy("127.0.0.1:7890")
    )
    assert namespace["open_with_config"](config).is_ok()
    opens = [call for call in fake.calls if call[0] == "open"]
    assert opens == [
        (
            "open",
            "edge",
            False,
            1600,
            900,
            15000,
            "127.0.0.1:7890",
            "",
            "",
            [],
            "normal",
            0,
            False,
        )
    ]


# ---------------------------------------------------------------------------
# Arguments refused before the seam is asked
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", ["netscape", "", "  ", "chrome headless"])
def test_unknown_browser_is_refused(namespace, fake, kind: str) -> None:
    message = _error(namespace["open_browser"](kind))
    assert message.startswith("unsupported: "), message
    assert [call for call in fake.calls if call[0] == "open"] == []


@pytest.mark.parametrize("kind", ["Chrome", " FIREFOX ", "Edge"])
def test_browser_name_is_case_and_space_insensitive(namespace, fake, kind: str) -> None:
    assert namespace["open_browser"](kind).is_ok()
    opens = [call for call in fake.calls if call[0] == "open"]
    assert opens[0][1] in {"chrome", "firefox", "edge"}


@pytest.mark.parametrize(
    "configure",
    [
        lambda ns: ns["config"]("chrome").with_window(0, 720),
        lambda ns: ns["config"]("chrome").with_window(1280, -1),
        lambda ns: ns["config"]("chrome").with_timeout(0),
        lambda ns: ns["config"]("chrome").with_timeout(-5),
    ],
)
def test_bad_window_or_timeout_is_refused(namespace, fake, configure) -> None:
    message = _error(namespace["open_with_config"](configure(namespace)))
    assert message.startswith("invalid: "), message
    assert [call for call in fake.calls if call[0] == "open"] == []


def test_navigate_rejects_other_schemes(namespace, fake) -> None:
    browser = _open(namespace)
    for url in ("ftp://example.test/x", "example.test", "javascript:void(0)", ""):
        message = _error(browser.navigate_to(url))
        assert message.startswith("unsupported: "), message
    assert fake.visited == []


def test_empty_selector_is_refused(namespace, fake) -> None:
    browser = _open(namespace)
    message = _error(browser.wait_for_css("   "))
    assert message.startswith("invalid: "), message
    assert [call for call in fake.calls if call[0] == "wait_css"] == []


def test_non_positive_lookup_timeout_is_refused(namespace, fake) -> None:
    browser = _open(namespace)
    assert _error(browser.wait_for_css_within("#search", 0)).startswith("invalid: ")


# ---------------------------------------------------------------------------
# The happy path, asserted on what the seam was asked
# ---------------------------------------------------------------------------


def test_open_reports_kind_and_timeout(namespace, fake) -> None:
    browser = _open(namespace, "firefox")
    assert browser.kind() == "firefox"
    assert browser.timeout() == 15
    opens = [call for call in fake.calls if call[0] == "open"]
    assert opens == [
        (
            "open",
            "firefox",
            False,
            1280,
            720,
            15000,
            "",
            "",
            "",
            [],
            "normal",
            0,
            False,
        )
    ]


def test_navigate_forwards_the_trimmed_url(namespace, fake) -> None:
    browser = _open(namespace)
    assert browser.navigate_to("  http://example.test/  ").is_ok()
    assert fake.visited == ["http://example.test/"]


def test_https_and_file_urls_are_accepted(namespace, fake) -> None:
    browser = _open(namespace)
    assert browser.navigate_to("https://example.test/").is_ok()
    assert browser.navigate_to("file:///tmp/page.html").is_ok()
    assert fake.visited == ["https://example.test/", "file:///tmp/page.html"]


def test_wait_for_css_passes_the_default_timeout_in_milliseconds(
    namespace, fake
) -> None:
    browser = _open(namespace)
    element = browser.wait_for_css("#search").unwrap()
    assert element.css_selector() == "#search"
    waits = [call for call in fake.calls if call[0] == "wait_css"]
    assert waits == [("wait_css", 1, "#search", 15000)]


def test_wait_for_css_within_uses_its_own_timeout(namespace, fake) -> None:
    browser = _open(namespace)
    element = browser.wait_for_css_within("#go", 3).unwrap()
    assert element.css_selector() == "#go"
    waits = [call for call in fake.calls if call[0] == "wait_css"]
    assert waits == [("wait_css", 1, "#go", 3000)]


def test_element_verbs_reach_the_seam(namespace, fake) -> None:
    browser = _open(namespace)
    box = browser.wait_for_css("#search").unwrap()
    assert box.type_text("hello polyglot").is_ok()
    assert box.click().is_ok()
    assert box.get_text().unwrap() == "search box"
    assert fake.typed == ["hello polyglot"]
    assert fake.clicked == [100]


def test_query_all_css_returns_one_element_per_match(namespace, fake) -> None:
    browser = _open(namespace)
    items = browser.query_all_css(".item").unwrap()
    assert len(items) == 3
    assert [item.css_selector() for item in items] == [".item", ".item", ".item"]
    assert [item.get_text().unwrap() for item in items] == ["first", "second", "third"]


def test_query_all_css_forwards_the_default_timeout(namespace, fake) -> None:
    browser = _open(namespace)
    browser.query_all_css(".item").unwrap()
    calls = [call for call in fake.calls if call[0] == "query_all_css"]
    assert calls == [("query_all_css", 1, ".item", 15000)]


def test_query_all_css_within_uses_its_own_timeout(namespace, fake) -> None:
    browser = _open(namespace)
    browser.query_all_css_within(".item", 4).unwrap()
    calls = [call for call in fake.calls if call[0] == "query_all_css"]
    assert calls == [("query_all_css", 1, ".item", 4000)]


def test_query_all_css_returns_a_fresh_snapshot(namespace, fake) -> None:
    browser = _open(namespace)
    first = browser.query_all_css(".item").unwrap()
    second = browser.query_all_css(".item").unwrap()
    assert len(first) == len(second) == 3
    # Each call allocates its own handles; nothing is cached or shared.
    assert [item.get_text().unwrap() for item in first] == [
        item.get_text().unwrap() for item in second
    ]
    assert [item.get_text().unwrap() for item in first] == ["first", "second", "third"]


def test_query_all_css_with_no_matches_is_a_timeout(namespace, fake) -> None:
    browser = _open(namespace)
    message = _error(browser.query_all_css(".absent"))
    assert message.startswith("timeout: "), message
    assert ".absent" in message


def test_query_all_css_never_returns_an_empty_vector(namespace, fake) -> None:
    """A zero-match answer must be an error, not an empty list.

    A caller that loops over the result cannot tell "the page has none of these"
    from "none appeared in time", so the module refuses to say the first when it
    means the second.
    """
    browser = _open(namespace)
    fake.groups[".empty"] = []
    result = browser.query_all_css(".empty")
    assert result.is_err()


def test_query_all_css_refuses_an_empty_selector(namespace, fake) -> None:
    browser = _open(namespace)
    message = _error(browser.query_all_css("  "))
    assert message.startswith("invalid: "), message
    assert [call for call in fake.calls if call[0] == "query_all_css"] == []


def test_query_all_css_within_refuses_a_bad_timeout(namespace, fake) -> None:
    browser = _open(namespace)
    for seconds in (0, -3):
        assert _error(browser.query_all_css_within(".item", seconds)).startswith(
            "invalid: "
        )


def test_query_all_css_reports_element_failure(namespace, fake) -> None:
    browser = _open(namespace)
    fake.queue_fault("query_all_css", "element")
    assert _error(browser.query_all_css(".item")).startswith("element: ")


def test_query_all_then_click_reaches_the_batch_handle(namespace, fake) -> None:
    browser = _open(namespace)
    items = browser.query_all_css(".item").unwrap()
    assert items[1].click().is_ok()
    assert fake.clicked == [1002]


def test_element_query_all_scopes_to_its_own_subtree(namespace, fake) -> None:
    browser = _open(namespace)
    table = browser.wait_for_css("#go").unwrap()
    fake.children["101:td"] = ["cell one", "cell two"]
    cells = table.query_all_css("td").unwrap()
    assert [cell.get_text().unwrap() for cell in cells] == ["cell one", "cell two"]
    calls = [call for call in fake.calls if call[0] == "query_all_css_in"]
    assert calls == [("query_all_css_in", 101, "td", 15000)]


def test_element_query_all_inherits_the_browser_timeout(namespace, fake) -> None:
    browser = _open(namespace)
    table = browser.wait_for_css("#go").unwrap()
    fake.children["101:td"] = ["only"]
    table.query_all_css_within("td", 3).unwrap()
    calls = [call for call in fake.calls if call[0] == "query_all_css_in"]
    assert calls == [("query_all_css_in", 101, "td", 3000)]


def test_element_query_all_with_no_descendants_is_a_timeout(namespace, fake) -> None:
    browser = _open(namespace)
    table = browser.wait_for_css("#go").unwrap()
    message = _error(table.query_all_css("td"))
    assert message.startswith("timeout: "), message


def test_element_query_all_refuses_an_empty_selector(namespace, fake) -> None:
    browser = _open(namespace)
    table = browser.wait_for_css("#go").unwrap()
    assert _error(table.query_all_css(" ")).startswith("invalid: ")
    assert [call for call in fake.calls if call[0] == "query_all_css_in"] == []


def test_element_query_all_reports_element_failure(namespace, fake) -> None:
    browser = _open(namespace)
    table = browser.wait_for_css("#go").unwrap()
    fake.queue_fault("query_all_css_in", "element")
    assert _error(table.query_all_css("td")).startswith("element: ")


def test_query_all_css_or_empty_spells_none_as_an_empty_vector(namespace, fake) -> None:
    browser = _open(namespace)
    assert browser.query_all_css_or_empty(".absent").unwrap() == []


def test_query_all_css_or_empty_returns_matches(namespace, fake) -> None:
    browser = _open(namespace)
    items = browser.query_all_css_or_empty(".item").unwrap()
    assert [item.get_text().unwrap() for item in items] == ["first", "second", "third"]


def test_query_all_css_or_empty_still_reports_other_errors(namespace, fake) -> None:
    browser = _open(namespace)
    fake.queue_fault("query_all_css", "detached")
    assert _error(browser.query_all_css_or_empty(".item")).startswith("detached: ")
    assert _error(browser.query_all_css_or_empty("")).startswith("invalid: ")


def test_get_title_reads_the_document_title(namespace, fake) -> None:
    browser = _open(namespace)
    assert browser.get_title().unwrap() == "Example Domain"


def test_get_title_reports_a_closed_browser(namespace, fake) -> None:
    browser = _open(namespace)
    fake.queue_fault("get_title", "detached")
    assert _error(browser.get_title()).startswith("detached: ")


def test_execute_js_returns_the_script_result(namespace, fake) -> None:
    browser = _open(namespace)
    assert browser.execute_js("return document.title;", _Option.none()).unwrap() == (
        "Example Domain"
    )


def test_execute_js_passes_no_arguments_when_none(namespace, fake) -> None:
    browser = _open(namespace)
    browser.execute_js("return 1 + 1;", _Option.none()).unwrap()
    assert fake.calls[-1] == ("execute_js", 1, "return 1 + 1;", [])


def test_execute_js_forwards_arguments_in_order(namespace, fake) -> None:
    browser = _open(namespace)
    browser.execute_js(
        "return arguments[0] + arguments[1];",
        _Option.some(["a", "b"]),
    ).unwrap()
    assert fake.calls[-1] == (
        "execute_js",
        1,
        "return arguments[0] + arguments[1];",
        ["a", "b"],
    )


def test_execute_js_refuses_an_empty_script(namespace, fake) -> None:
    browser = _open(namespace)
    assert _error(browser.execute_js("   ", _Option.none())).startswith("invalid: ")
    assert [call for call in fake.calls if call[0] == "execute_js"] == []


def test_execute_js_reports_a_failing_script(namespace, fake) -> None:
    browser = _open(namespace)
    fake.queue_fault("execute_js", "element")
    assert _error(browser.execute_js("throw 1;", _Option.none())).startswith(
        "element: "
    )


def test_scroll_to_forwards_the_point(namespace, fake) -> None:
    browser = _open(namespace)
    browser.scroll_to(0, 1200).unwrap()
    assert fake.scrolls == [(0, 1200)]


def test_scroll_to_refuses_a_negative_point(namespace, fake) -> None:
    browser = _open(namespace)
    assert _error(browser.scroll_to(-1, 0)).startswith("invalid: ")
    assert _error(browser.scroll_to(0, -5)).startswith("invalid: ")
    assert fake.scrolls == []


def test_wait_page_ready_uses_the_browser_timeout(namespace, fake) -> None:
    browser = _open(namespace)
    browser.wait_page_ready().unwrap()
    assert fake.ready_waits == [15000]


def test_wait_page_ready_within_uses_its_own(namespace, fake) -> None:
    browser = _open(namespace)
    browser.wait_page_ready_within(4).unwrap()
    assert fake.ready_waits == [4000]
    assert _error(browser.wait_page_ready_within(0)).startswith("invalid: ")


def test_wait_page_ready_reports_a_page_that_never_finishes(namespace, fake) -> None:
    browser = _open(namespace)
    fake.queue_fault("wait_ready", "timeout")
    assert _error(browser.wait_page_ready()).startswith("timeout: ")


def test_get_attribute_reads_one_attribute(namespace, fake) -> None:
    browser = _open(namespace)
    link = browser.wait_for_css("#go").unwrap()
    assert link.get_attribute("href").unwrap() == "/next"


def test_get_attribute_reports_an_absent_attribute(namespace, fake) -> None:
    browser = _open(namespace)
    link = browser.wait_for_css("#go").unwrap()
    message = _error(link.get_attribute("data-absent"))
    assert message.startswith("element: "), message
    assert "data-absent" in message


def test_get_attribute_refuses_an_empty_name(namespace, fake) -> None:
    browser = _open(namespace)
    link = browser.wait_for_css("#go").unwrap()
    assert _error(link.get_attribute("  ")).startswith("invalid: ")
    assert [call for call in fake.calls if call[0] == "get_attr"] == []


def test_get_attribute_reports_a_detached_element(namespace, fake) -> None:
    browser = _open(namespace)
    link = browser.wait_for_css("#go").unwrap()
    fake.queue_fault("get_attr", "detached")
    assert _error(link.get_attribute("href")).startswith("detached: ")


def test_element_clear_reaches_the_seam(namespace, fake) -> None:
    browser = _open(namespace)
    box = browser.wait_for_css("#search").unwrap()
    box.clear().unwrap()
    assert fake.cleared == [100]


def test_element_scroll_into_view_reaches_the_seam(namespace, fake) -> None:
    browser = _open(namespace)
    box = browser.wait_for_css("#search").unwrap()
    box.scroll_into_view().unwrap()
    assert fake.scrolled_into_view == [100]


def test_get_html_returns_the_page(namespace, fake) -> None:
    browser = _open(namespace)
    browser.navigate_to("http://example.test/").unwrap()
    assert "hello" in browser.get_html().unwrap()


def test_screenshot_returns_bytes(namespace, fake) -> None:
    browser = _open(namespace)
    data = browser.screenshot_png().unwrap()
    assert bytes(data).startswith(b"\x89PNG")


def test_close_is_idempotent(namespace, fake) -> None:
    browser = _open(namespace)
    assert browser.close_browser().is_ok()
    assert browser.close_browser().is_ok()
    assert fake.close_calls == 2


# ---------------------------------------------------------------------------
# Failures carried back from the seam, classified
# ---------------------------------------------------------------------------


def test_launch_failure_is_reported_as_launch(namespace, fake) -> None:
    fake.queue_fault("open", "launch")
    message = _error(namespace["open_browser"]("chrome"))
    assert message.startswith("launch: "), message


def test_missing_package_is_reported_as_not_installed(namespace, fake) -> None:
    fake.queue_fault("open", "not-installed")
    message = _error(namespace["open_browser"]("chrome"))
    assert message.startswith("not-installed: "), message


def test_missing_element_is_reported_as_timeout(namespace, fake) -> None:
    browser = _open(namespace)
    message = _error(browser.wait_for_css("#absent"))
    assert message.startswith("timeout: "), message
    assert "#absent" in message


def test_element_failure_is_reported_as_element(namespace, fake) -> None:
    browser = _open(namespace)
    box = browser.wait_for_css("#search").unwrap()
    fake.queue_fault("click", "element")
    assert _error(box.click()).startswith("element: ")


def test_navigation_failure_is_reported_as_navigation(namespace, fake) -> None:
    browser = _open(namespace)
    fake.unreachable.add("http://gone.test/")
    message = _error(browser.navigate_to("http://gone.test/"))
    assert message.startswith("navigation: "), message


def test_navigation_failure_stops_the_chain(namespace, fake) -> None:
    browser = _open(namespace)
    fake.queue_fault("goto", "timeout")
    assert _error(browser.navigate_to("http://slow.test/")).startswith("timeout: ")


def test_quit_failure_is_reported(namespace, fake) -> None:
    browser = _open(namespace)
    fake.queue_fault("quit", "launch")
    assert _error(browser.close_browser()).startswith("launch: ")


# ---------------------------------------------------------------------------
# The real seam: no browser here, and that has to be a clean failure
# ---------------------------------------------------------------------------


def _run_program(tmp_path: Path, body: str) -> list[str]:
    path = tmp_path / "probe.poly"
    path.write_text(
        f'include!("std:selenium");\n\nfn main() -> i64 {{\n{body}\n    0\n}}\n',
        encoding="utf-8",
    )
    env = os.environ.copy()
    pythonpath = str(ROOT)
    if env.get("PYTHONPATH"):
        pythonpath += os.pathsep + env["PYTHONPATH"]
    env["PYTHONPATH"] = pythonpath
    done = subprocess.run(
        [sys.executable, "-m", "api.cli", "run", str(path)],
        cwd=str(ROOT),
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=180,
    )
    assert done.returncode == 0, done.stderr
    lines = done.stdout.splitlines()
    if lines and lines[-1].strip() == "0":
        lines.pop()
    return lines


def _real_kind() -> str:
    value = os.environ.get("SELENIUM_BROWSER", "chrome").strip().lower()
    return value or "chrome"


def test_real_seam_reports_a_missing_browser_instead_of_hanging(tmp_path) -> None:
    lines = _run_program(
        tmp_path,
        '    let opened = selenium::open_browser("chrome");\n'
        "    match opened {\n"
        "        Ok(br) => {\n"
        '            println!("opened");\n'
        "            br.close_browser().unwrap();\n"
        "        }\n"
        "        Err(problem) => {\n"
        '            println!("{}", selenium::error_kind(problem));\n'
        "        }\n"
        "    }",
    )
    # A machine without the package, or with it but without a driver, fails
    # differently; both are honest failures of the *call*.
    assert lines in (["not-installed"], ["launch"], ["opened"]), lines


def test_real_seam_refuses_an_unknown_browser_without_starting_one(tmp_path) -> None:
    lines = _run_program(
        tmp_path,
        '    let opened = selenium::open_browser("netscape");\n'
        "    match opened {\n"
        '        Ok(_br) => { println!("accepted"); }\n'
        '        Err(problem) => { println!("{}", selenium::error_kind(problem)); }\n'
        "    }",
    )
    assert lines == ["unsupported"]


# ---------------------------------------------------------------------------
# Lookup strategies (By)
# ---------------------------------------------------------------------------


def test_by_constructors_carry_strategy_and_value(namespace) -> None:
    By = namespace["By"]
    for method, strategy in (
        ("css", "css"),
        ("xpath", "xpath"),
        ("link_text", "link_text"),
        ("partial_link_text", "partial_link_text"),
        ("tag_name", "tag_name"),
        ("name", "name"),
        ("class_name", "class_name"),
        ("id", "id"),
    ):
        by = getattr(By, method)("value")
        assert by.strategy_name() == strategy
        assert by.selector_value() == "value"


def test_find_uses_the_strategy_seam(namespace, fake) -> None:
    By = namespace["By"]
    browser = _open(namespace)
    element = browser.find(By.css("#search")).unwrap()
    assert element.get_text().unwrap() == "search box"
    calls = [call for call in fake.calls if call[0] == "find"]
    assert calls == [("find", 1, "css", "#search", 15000)]


def test_find_forwards_xpath_to_the_seam(namespace, fake) -> None:
    By = namespace["By"]
    browser = _open(namespace)
    fake.elements["//a[@href]"] = "a link"
    element = browser.find(By.xpath("//a[@href]")).unwrap()
    assert element.get_text().unwrap() == "a link"
    calls = [call for call in fake.calls if call[0] == "find"]
    assert calls == [("find", 1, "xpath", "//a[@href]", 15000)]


def test_find_refuses_an_empty_value(namespace, fake) -> None:
    By = namespace["By"]
    browser = _open(namespace)
    message = _error(browser.find(By.css("  ")))
    assert message.startswith("invalid: "), message
    assert [call for call in fake.calls if call[0] == "find"] == []


def test_find_reports_timeout_and_invalid_separately(namespace, fake) -> None:
    By = namespace["By"]
    browser = _open(namespace)
    assert _error(browser.find(By.css("#absent"))).startswith("timeout: ")
    fake.queue_fault("find", "invalid")
    assert _error(browser.find(By.css("#search"))).startswith("invalid: ")


def test_find_all_returns_one_element_per_match(namespace, fake) -> None:
    By = namespace["By"]
    browser = _open(namespace)
    items = browser.find_all(By.css(".item")).unwrap()
    assert [item.get_text().unwrap() for item in items] == ["first", "second", "third"]
    calls = [call for call in fake.calls if call[0] == "find_all"]
    assert calls == [("find_all", 1, "css", ".item", 15000)]


def test_find_or_empty_spells_none_as_an_empty_vector(namespace, fake) -> None:
    By = namespace["By"]
    browser = _open(namespace)
    assert browser.find_or_empty(By.css(".absent")).unwrap() == []
    items = browser.find_or_empty(By.css(".item")).unwrap()
    assert len(items) == 3


def test_element_find_and_find_all_scope_to_the_element(namespace, fake) -> None:
    By = namespace["By"]
    browser = _open(namespace)
    table = browser.wait_for_css("#go").unwrap()
    fake.children["101:td"] = ["cell one", "cell two"]
    cell = table.find(By.tag_name("td")).unwrap()
    assert cell.get_text().unwrap() == "cell one"
    cells = table.find_all(By.tag_name("td")).unwrap()
    assert [item.get_text().unwrap() for item in cells] == ["cell one", "cell two"]
    calls = [call for call in fake.calls if call[0] in {"find_in", "find_all_in"}]
    assert calls == [
        ("find_in", 101, "tag_name", "td", 15000),
        ("find_all_in", 101, "tag_name", "td", 15000),
    ]


# ---------------------------------------------------------------------------
# Capabilities, cookies, storage, window geometry
# ---------------------------------------------------------------------------


def test_capabilities_and_supports(namespace, fake) -> None:
    browser = _open(namespace)
    caps = browser.capabilities().unwrap()
    assert "cookies" in caps
    assert "select" in caps
    assert "actions" in caps
    assert browser.supports("cookies") is True
    assert browser.supports("not-a-feature") is False
    fake.capabilities = "cookies,windows"
    assert browser.capabilities().unwrap() == ["cookies", "windows"]
    assert browser.supports("windows") is True
    assert browser.supports("alerts") is False


def test_cookies_round_trip(namespace, fake) -> None:
    browser = _open(namespace)
    browser.add_cookie("session", "abc").unwrap()
    cookies = browser.cookies().unwrap()
    assert [(cookie.name(), cookie.value()) for cookie in cookies] == [
        ("session", "abc")
    ]
    assert cookies[0].domain() == ""
    assert cookies[0].path() == "/"
    assert cookies[0].is_secure() is False
    assert cookies[0].is_http_only() is False
    assert cookies[0].expiry_sec() == 0
    browser.delete_cookie("session").unwrap()
    assert browser.cookies().unwrap() == []
    browser.add_cookie("a", "1").unwrap()
    browser.add_cookie("b", "2").unwrap()
    browser.delete_all_cookies().unwrap()
    assert browser.cookies().unwrap() == []


def test_cookie_names_are_checked_before_the_seam(namespace, fake) -> None:
    browser = _open(namespace)
    assert _error(browser.add_cookie("  ", "x")).startswith("invalid: ")
    assert _error(browser.delete_cookie("  ")).startswith("invalid: ")
    assert [
        call for call in fake.calls if call[0] in {"add_cookie", "delete_cookie"}
    ] == []


def test_local_and_session_storage_round_trip(namespace, fake) -> None:
    browser = _open(namespace)
    browser.local_storage_set("theme", "dark").unwrap()
    assert browser.local_storage_get("theme").unwrap() == "dark"
    browser.local_storage_remove("theme").unwrap()
    assert _error(browser.local_storage_get("theme")).startswith("element: ")
    browser.session_storage_set("tab", "one").unwrap()
    assert browser.session_storage_get("tab").unwrap() == "one"
    assert _error(browser.session_storage_get("tabx")).startswith("element: ")


def test_storage_keys_are_checked_before_the_seam(namespace, fake) -> None:
    browser = _open(namespace)
    assert _error(browser.local_storage_set("  ", "x")).startswith("invalid: ")
    assert _error(browser.local_storage_get("  ")).startswith("invalid: ")
    assert _error(browser.session_storage_remove("  ")).startswith("invalid: ")
    assert [
        call
        for call in fake.calls
        if call[0] in {"set_storage", "get_storage", "remove_storage"}
    ] == []


def test_window_rect_round_trip(namespace, fake) -> None:
    browser = _open(namespace)
    assert browser.window_rect().unwrap() == [0, 0, 1280, 720]
    browser.set_window_rect(10, 20, 800, 600).unwrap()
    assert browser.window_rect().unwrap() == [10, 20, 800, 600]
    browser.maximize_window().unwrap()
    assert fake.maximize_calls == 1


def test_set_window_rect_refuses_non_positive_size(namespace, fake) -> None:
    browser = _open(namespace)
    assert _error(browser.set_window_rect(0, 0, 0, 600)).startswith("invalid: ")
    assert [call for call in fake.calls if call[0] == "set_window_rect"] == []


# ---------------------------------------------------------------------------
# Element state and interactions
# ---------------------------------------------------------------------------


def test_element_state_reads_defaults_and_overrides(namespace, fake) -> None:
    browser = _open(namespace)
    box = browser.wait_for_css("#search").unwrap()
    assert box.is_displayed().unwrap() is True
    assert box.is_enabled().unwrap() is True
    assert box.is_selected().unwrap() is False
    assert box.tag_name().unwrap() == "div"
    assert box.rect().unwrap() == [0, 0, 10, 10]
    fake.displayed[100] = False
    fake.enabled[100] = False
    fake.selected[100] = True
    fake.tags[100] = "input"
    fake.rects[100] = [1, 2, 3, 4]
    assert box.is_displayed().unwrap() is False
    assert box.is_enabled().unwrap() is False
    assert box.is_selected().unwrap() is True
    assert box.tag_name().unwrap() == "input"
    assert box.rect().unwrap() == [1, 2, 3, 4]


def test_element_interactions_reach_the_seam(namespace, fake) -> None:
    browser = _open(namespace)
    box = browser.wait_for_css("#search").unwrap()
    box.hover().unwrap()
    box.double_click().unwrap()
    box.submit().unwrap()
    assert fake.hovered == [100]
    assert fake.double_clicked == [100]
    assert fake.submitted == [100]


def test_element_state_reports_a_detached_handle(namespace, fake) -> None:
    browser = _open(namespace)
    box = browser.wait_for_css("#search").unwrap()
    fake.queue_fault("element_is_displayed", "detached")
    assert _error(box.is_displayed()).startswith("detached: ")


# ---------------------------------------------------------------------------
# Alerts, frames and windows
# ---------------------------------------------------------------------------


def test_alert_actions_reach_the_seam(namespace, fake) -> None:
    browser = _open(namespace)
    alert = browser.alert()
    assert alert.text().unwrap() == "fake alert"
    alert.accept().unwrap()
    alert.dismiss().unwrap()
    alert.send_keys("ok").unwrap()
    assert fake.alert_actions == ["accept", "dismiss", "send:ok"]


def test_alert_failure_is_reported(namespace, fake) -> None:
    browser = _open(namespace)
    fake.queue_fault("alert_accept", "element")
    assert _error(browser.alert().accept()).startswith("element: ")


def test_frame_switching_and_scoped_lookup(namespace, fake) -> None:
    fake.frame_total = 1
    browser = _open(namespace)
    assert browser.frame_count().unwrap() == 1
    frame = browser.switch_to_frame(0).unwrap()
    assert frame.frame_index() == 0
    assert fake.frames_switched == [0]
    assert browser.switch_to_default_content().is_ok()
    assert browser.switch_to_parent_frame().is_ok()
    assert fake.default_content_calls == 1
    assert fake.parent_frame_calls == 1
    assert _error(browser.switch_to_frame(-1)).startswith("invalid: ")


def test_frame_find_uses_the_switched_context(namespace, fake) -> None:
    fake.frame_total = 1
    browser = _open(namespace)
    frame = browser.switch_to_frame(0).unwrap()
    element = frame.find(namespace["By"].css("#search")).unwrap()
    assert element.get_text().unwrap() == "search box"


def test_window_handles_switching_and_new_tab(namespace, fake) -> None:
    browser = _open(namespace)
    handles = browser.window_handles().unwrap()
    assert [item.handle_id() for item in handles] == ["win-1"]
    assert browser.current_window().unwrap().handle_id() == "win-1"
    tab = browser.new_tab("http://example.test/").unwrap()
    assert tab.handle_id() == "win-2"
    assert fake.new_tabs == ["http://example.test/"]
    assert browser.current_window().unwrap().handle_id() == "win-2"
    browser.switch_to_window(handles[0]).unwrap()
    assert fake.window_switches == ["win-1"]
    browser.close_window().unwrap()
    assert fake.close_window_calls == 1


def test_new_tab_refuses_a_bad_scheme_before_the_seam(namespace, fake) -> None:
    browser = _open(namespace)
    assert _error(browser.new_tab("javascript:void(0)")).startswith("unsupported: ")
    assert fake.new_tabs == []


def test_navigation_helpers_reach_the_seam(namespace, fake) -> None:
    browser = _open(namespace)
    browser.back().unwrap()
    browser.forward().unwrap()
    browser.refresh().unwrap()
    browser.navigate_to("http://example.test/").unwrap()
    assert browser.current_url().unwrap() == "http://example.test/"
    names = [call[0] for call in fake.calls]
    assert names[-5:] == ["back", "forward", "refresh", "goto", "current_url"]


# ---------------------------------------------------------------------------
# Config fields wired to the seam
# ---------------------------------------------------------------------------


def test_config_extra_getters_and_builders(namespace) -> None:
    config = (
        namespace["config"]("chrome")
        .with_user_agent("poly/1")
        .with_download_dir("/tmp/downloads")
        .with_args(["a", "b"])
        .with_page_load_strategy("Eager")
        .with_implicit_wait_ms(250)
        .with_strict_file_interactability(True)
    )
    assert config.get_user_agent().unwrap() == "poly/1"
    assert config.get_download_dir().unwrap() == "/tmp/downloads"
    assert config.get_args() == ["a", "b"]
    assert config.get_page_load_strategy() == "eager"
    assert config.get_implicit_wait_ms() == 250
    assert config.is_strict_file_interactability() is True


def test_config_defaults_for_extra_fields(namespace) -> None:
    config = namespace["config"]("firefox")
    assert config.get_user_agent().is_none() is True
    assert config.get_download_dir().is_none() is True
    assert config.get_args() == []
    assert config.get_page_load_strategy() == "normal"
    assert config.get_implicit_wait_ms() == 0
    assert config.is_strict_file_interactability() is False


def test_config_extra_fields_reach_the_seam(namespace, fake) -> None:
    config = (
        namespace["config"]("chrome")
        .with_user_agent("poly/1")
        .with_download_dir("/tmp/downloads")
        .with_args(["a", "b"])
        .with_page_load_strategy("Eager")
        .with_implicit_wait_ms(250)
        .with_strict_file_interactability(True)
    )
    assert namespace["open_with_config"](config).is_ok()
    opens = [call for call in fake.calls if call[0] == "open"]
    assert opens == [
        (
            "open",
            "chrome",
            False,
            1280,
            720,
            15000,
            "",
            "poly/1",
            "/tmp/downloads",
            ["a", "b"],
            "eager",
            250,
            True,
        )
    ]


@pytest.mark.parametrize("strategy", ["fast", "", "  "])
def test_unknown_page_load_strategy_is_refused(namespace, fake, strategy) -> None:
    config = namespace["config"]("chrome").with_page_load_strategy(strategy)
    message = _error(namespace["open_with_config"](config))
    assert message.startswith("invalid: "), message
    assert [call for call in fake.calls if call[0] == "open"] == []


def test_negative_implicit_wait_is_refused(namespace, fake) -> None:
    config = namespace["config"]("chrome").with_implicit_wait_ms(-1)
    message = _error(namespace["open_with_config"](config))
    assert message.startswith("invalid: "), message
    assert [call for call in fake.calls if call[0] == "open"] == []


# ---------------------------------------------------------------------------
# Strategies on Element
# ---------------------------------------------------------------------------


def test_elements_remember_their_strategy(namespace, fake) -> None:
    By = namespace["By"]
    browser = _open(namespace)
    fake.elements["//a[@href]"] = "a link"
    element = browser.find(By.xpath("//a[@href]")).unwrap()
    assert element.strategy_name() == "xpath"
    assert element.selector_value() == "//a[@href]"
    assert element.css_selector() == "//a[@href]"
    box = browser.wait_for_css("#search").unwrap()
    assert box.strategy_name() == "css"
    items = browser.find_all(By.css(".item")).unwrap()
    assert [item.strategy_name() for item in items] == ["css", "css", "css"]


# ---------------------------------------------------------------------------
# Select
# ---------------------------------------------------------------------------


def _select_fixture(namespace, fake):
    fake.option_texts[100] = ["One", "Two", "Three"]
    fake.option_values[100] = ["one", "two", "three"]
    browser = _open(namespace)
    element = browser.wait_for_css("#search").unwrap()
    return browser, element.select()


def test_select_lists_options_and_single_selection(namespace, fake) -> None:
    _browser, select = _select_fixture(namespace, fake)
    assert select.is_multiple().unwrap() is False
    assert select.options().unwrap() == ["One", "Two", "Three"]
    assert select.option_values().unwrap() == ["one", "two", "three"]
    assert select.selected_options().unwrap() == []
    select.select_by_visible_text("Two").unwrap()
    assert select.selected_options().unwrap() == ["Two"]
    assert select.selected_values().unwrap() == ["two"]
    select.select_by_value("three").unwrap()
    assert select.selected_options().unwrap() == ["Three"]
    select.select_by_index(0).unwrap()
    assert select.selected_values().unwrap() == ["one"]
    select.deselect_by_index(0).unwrap()
    assert select.selected_options().unwrap() == []
    assert fake.select_actions == [
        (100, "select_by_visible_text", "Two"),
        (100, "select_by_value", "three"),
        (100, "select_by_index", "0"),
        (100, "deselect_by_index", "0"),
    ]


def test_select_multiple_and_deselect_all(namespace, fake) -> None:
    fake.option_texts[100] = ["One", "Two", "Three"]
    fake.option_values[100] = ["one", "two", "three"]
    fake.multiple_select[100] = True
    browser = _open(namespace)
    select = browser.wait_for_css("#search").unwrap().select()
    assert select.is_multiple().unwrap() is True
    select.select_by_visible_text("One").unwrap()
    select.select_by_value("three").unwrap()
    assert select.selected_options().unwrap() == ["One", "Three"]
    select.deselect_by_visible_text("One").unwrap()
    assert select.selected_values().unwrap() == ["three"]
    select.select_by_index(0).unwrap()
    select.deselect_all().unwrap()
    assert select.selected_options().unwrap() == []


def test_select_refuses_bad_arguments_before_the_seam(namespace, fake) -> None:
    _browser, select = _select_fixture(namespace, fake)
    assert _error(select.select_by_visible_text("  ")).startswith("invalid: ")
    assert _error(select.select_by_value("  ")).startswith("invalid: ")
    assert _error(select.select_by_index(-1)).startswith("invalid: ")
    assert _error(select.deselect_by_visible_text("")).startswith("invalid: ")
    assert _error(select.deselect_by_value(" ")).startswith("invalid: ")
    assert _error(select.deselect_by_index(-2)).startswith("invalid: ")
    assert fake.select_actions == []


def test_select_missing_option_is_element_error(namespace, fake) -> None:
    _browser, select = _select_fixture(namespace, fake)
    assert _error(select.select_by_visible_text("Nope")).startswith("element: ")
    assert _error(select.select_by_index(9)).startswith("element: ")


def test_select_failures_are_reported(namespace, fake) -> None:
    _browser, select = _select_fixture(namespace, fake)
    fake.queue_fault("select_action", "detached")
    assert _error(select.select_by_visible_text("One")).startswith("detached: ")
    fake.queue_fault("select_options", "element")
    assert _error(select.options()).startswith("element: ")
    fake.queue_fault("select_is_multiple", "element")
    assert _error(select.is_multiple()).startswith("element: ")


# ---------------------------------------------------------------------------
# File upload and action chains
# ---------------------------------------------------------------------------


def test_upload_forwards_the_path(namespace, fake) -> None:
    browser = _open(namespace)
    field = browser.wait_for_css("#go").unwrap()
    field.upload_file("/tmp/report.txt").unwrap()
    assert fake.uploaded == [(101, "/tmp/report.txt")]
    assert _error(field.upload_file("  ")).startswith("invalid: ")
    fake.queue_fault("upload", "element")
    assert _error(field.upload_file("/tmp/other.txt")).startswith("element: ")


def test_action_chains_reach_the_seam(namespace, fake) -> None:
    browser = _open(namespace)
    source = browser.wait_for_css("#search").unwrap()
    target = browser.wait_for_css("#go").unwrap()
    source.click_and_hold().unwrap()
    target.right_click().unwrap()
    browser.drag_and_drop(source, target).unwrap()
    browser.key_down("SHIFT").unwrap()
    browser.key_up("SHIFT").unwrap()
    assert fake.held == [100]
    assert fake.right_clicked == [101]
    assert fake.dragged == [(100, 101)]
    assert fake.keys_down == ["SHIFT"]
    assert fake.keys_up == ["SHIFT"]


def test_action_chain_arguments_are_checked(namespace, fake) -> None:
    browser = _open(namespace)
    assert _error(browser.key_down("  ")).startswith("invalid: ")
    assert _error(browser.key_up("")).startswith("invalid: ")
    assert fake.keys_down == []
    assert fake.keys_up == []


def test_action_chain_failures_are_reported(namespace, fake) -> None:
    browser = _open(namespace)
    source = browser.wait_for_css("#search").unwrap()
    target = browser.wait_for_css("#go").unwrap()
    fake.queue_fault("right_click", "element")
    assert _error(source.right_click()).startswith("element: ")
    fake.queue_fault("click_and_hold", "element")
    assert _error(source.click_and_hold()).startswith("element: ")
    fake.queue_fault("drag_and_drop", "detached")
    assert _error(browser.drag_and_drop(source, target)).startswith("detached: ")
    fake.queue_fault("key_down", "element")
    assert _error(browser.key_down("SHIFT")).startswith("element: ")
    fake.queue_fault("key_up", "element")
    assert _error(browser.key_up("SHIFT")).startswith("element: ")


# ---------------------------------------------------------------------------
# Waits for url, title, clickability and staleness
# ---------------------------------------------------------------------------


def test_url_and_title_waits_use_default_and_custom_timeouts(namespace, fake) -> None:
    browser = _open(namespace)
    browser.wait_for_url_contains("example.test").unwrap()
    browser.wait_for_url_contains_within("example.test", 4).unwrap()
    browser.wait_for_title_contains("Example").unwrap()
    browser.wait_for_title_contains_within("Example", 2).unwrap()
    assert fake.wait_urls == [("example.test", 15000), ("example.test", 4000)]
    assert fake.wait_titles == [("Example", 15000), ("Example", 2000)]
    assert _error(browser.wait_for_url_contains("  ")).startswith("invalid: ")
    assert _error(browser.wait_for_title_contains("")).startswith("invalid: ")
    assert _error(browser.wait_for_url_contains_within("x", 0)).startswith("invalid: ")
    assert _error(browser.wait_for_title_contains_within("x", -1)).startswith(
        "invalid: "
    )


def test_url_and_title_wait_timeouts(namespace, fake) -> None:
    browser = _open(namespace)
    fake.queue_fault("wait_url", "timeout")
    assert _error(browser.wait_for_url_contains("slow")).startswith("timeout: ")
    fake.queue_fault("wait_title", "timeout")
    assert _error(browser.wait_for_title_contains("slow")).startswith("timeout: ")


def test_element_waits_reach_the_seam(namespace, fake) -> None:
    browser = _open(namespace)
    box = browser.wait_for_css("#search").unwrap()
    box.wait_until_clickable().unwrap()
    box.wait_until_clickable_within(3).unwrap()
    box.wait_until_stale().unwrap()
    box.wait_until_stale_within(2).unwrap()
    assert fake.wait_clickable == [(100, 15000), (100, 3000)]
    assert fake.wait_stale == [(100, 15000), (100, 2000)]
    assert _error(box.wait_until_clickable_within(0)).startswith("invalid: ")
    assert _error(box.wait_until_stale_within(0)).startswith("invalid: ")


def test_element_wait_failures_are_reported(namespace, fake) -> None:
    browser = _open(namespace)
    box = browser.wait_for_css("#search").unwrap()
    fake.queue_fault("wait_clickable", "timeout")
    assert _error(box.wait_until_clickable()).startswith("timeout: ")
    fake.queue_fault("wait_stale", "timeout")
    assert _error(box.wait_until_stale()).startswith("timeout: ")


# ---------------------------------------------------------------------------
# Element style, DOM property and element screenshot
# ---------------------------------------------------------------------------


def test_element_css_value_and_property(namespace, fake) -> None:
    fake.styles["#search"] = {"color": "rgb(0, 0, 0)"}
    fake.properties["#search"] = {"value": "poly", "checked": "false"}
    browser = _open(namespace)
    box = browser.wait_for_css("#search").unwrap()
    assert box.get_css_value("color").unwrap() == "rgb(0, 0, 0)"
    assert box.get_property("value").unwrap() == "poly"
    assert box.get_property("checked").unwrap() == "false"
    assert _error(box.get_css_value("  ")).startswith("invalid: ")
    assert _error(box.get_property("  ")).startswith("invalid: ")
    assert _error(box.get_css_value("display")).startswith("element: ")
    assert _error(box.get_property("missing")).startswith("element: ")


def test_element_style_and_property_failures(namespace, fake) -> None:
    browser = _open(namespace)
    box = browser.wait_for_css("#search").unwrap()
    fake.queue_fault("css_value", "element")
    assert _error(box.get_css_value("color")).startswith("element: ")
    fake.queue_fault("get_property", "element")
    assert _error(box.get_property("value")).startswith("element: ")


def test_element_screenshot_returns_bytes(namespace, fake) -> None:
    browser = _open(namespace)
    box = browser.wait_for_css("#search").unwrap()
    data = box.screenshot_png().unwrap()
    assert bytes(data).startswith(b"\x89PNG")
    fake.queue_fault("element_screenshot", "detached")
    assert _error(box.screenshot_png()).startswith("detached: ")


# ---------------------------------------------------------------------------
# Cookies with fields
# ---------------------------------------------------------------------------


def test_cookie_fields_round_trip(namespace, fake) -> None:
    browser = _open(namespace)
    browser.add_cookie_full(
        "session", "abc", "example.test", "/app", True, True, 1700000000
    ).unwrap()
    cookies = browser.cookies().unwrap()
    assert len(cookies) == 1
    cookie = cookies[0]
    assert cookie.name() == "session"
    assert cookie.value() == "abc"
    assert cookie.domain() == "example.test"
    assert cookie.path() == "/app"
    assert cookie.is_secure() is True
    assert cookie.is_http_only() is True
    assert cookie.expiry_sec() == 1700000000
    assert fake.cookie_details["session"] == {
        "domain": "example.test",
        "path": "/app",
        "secure": True,
        "http_only": True,
        "expiry": 1700000000,
    }


def test_add_cookie_full_checks_name_and_expiry(namespace, fake) -> None:
    browser = _open(namespace)
    assert _error(
        browser.add_cookie_full("  ", "v", "", "", False, False, 0)
    ).startswith("invalid: ")
    assert _error(
        browser.add_cookie_full("n", "v", "", "", False, False, -1)
    ).startswith("invalid: ")
    assert [call for call in fake.calls if call[0] == "add_cookie_full"] == []
    fake.queue_fault("add_cookie_full", "element")
    assert _error(
        browser.add_cookie_full("n", "v", "", "", False, False, 0)
    ).startswith("element: ")


# ---------------------------------------------------------------------------
# Bug fixes and consistency
# ---------------------------------------------------------------------------


def test_page_load_strategy_is_normalized(namespace) -> None:
    config = namespace["config"]("chrome").with_page_load_strategy("  Eager ")
    assert config.get_page_load_strategy() == "eager"
    # Unknown values are kept so `Browser::open` can refuse them with `invalid`.
    assert (
        namespace["config"]("chrome")
        .with_page_load_strategy("bogus")
        .get_page_load_strategy()
        == "bogus"
    )


def test_config_alias_getters_and_proxy(namespace) -> None:
    config = namespace["config"]("Edge").with_proxy("127.0.0.1:8080")
    assert config.get_kind() == "Edge"
    assert config.get_timeout() == 15
    assert config.get_proxy().unwrap() == "127.0.0.1:8080"
    assert namespace["config"]("chrome").get_proxy().is_none() is True


def test_timeout_upper_bound_is_refused(namespace, fake) -> None:
    message = _error(
        namespace["open_with_config"](namespace["config"]("chrome").with_timeout(86401))
    )
    assert message.startswith("invalid: "), message
    assert [call for call in fake.calls if call[0] == "open"] == []


def test_splits_drop_a_trailing_empty_field(namespace, fake) -> None:
    browser = _open(namespace)
    fake.capabilities = "select, waits, "
    assert browser.capabilities().unwrap() == ["select", "waits"]


def test_cookie_expiry_overflow_saturates(namespace, fake) -> None:
    browser = _open(namespace)
    fake.cookies["big"] = "v"
    fake.cookie_details["big"] = {"expiry": 10**30}
    assert browser.cookies().unwrap()[0].expiry_sec() == 9223372036854775807


def test_about_blank_is_allowed_but_data_is_not(namespace, fake) -> None:
    browser = _open(namespace)
    assert browser.navigate_to("about:blank").is_ok()
    assert _error(browser.navigate_to("data:text/html,hi")).startswith("unsupported: ")
    handle = browser.new_tab("about:blank").unwrap()
    assert handle.handle_id() == "win-2"
    assert fake.new_tabs == ["about:blank"]


def test_supports_is_case_insensitive_and_false_on_failure(namespace, fake) -> None:
    browser = _open(namespace)
    assert browser.supports("Select") is True
    fake.queue_fault("capabilities", "element")
    assert browser.supports("select") is False


def test_by_from_name_and_errors(namespace) -> None:
    By = namespace["By"]
    by = By.from_name(" CSS ", ".item").unwrap()
    assert by.strategy_name() == "css"
    assert by.selector_value() == ".item"
    assert _error(By.from_name("bogus", "x")).startswith("invalid: ")


# ---------------------------------------------------------------------------
# New wait helpers
# ---------------------------------------------------------------------------


def test_wait_for_css_visible_and_clickable(namespace, fake) -> None:
    browser = _open(namespace)
    element = browser.wait_for_css_visible("#search").unwrap()
    assert element.css_selector() == "#search"
    assert fake.wait_conditions == [(100, "#search", "visible", 15000)]
    browser.wait_for_css_clickable_within("#go", 3).unwrap()
    assert fake.wait_conditions[-1] == (101, "#go", "clickable", 3000)
    assert _error(browser.wait_for_css_visible("  ")).startswith("invalid: ")
    assert _error(browser.wait_for_css_visible_within("#go", 0)).startswith("invalid: ")
    assert _error(browser.wait_for_css_visible(".absent")).startswith("timeout: ")
    fake.queue_fault("wait_css_condition", "detached")
    assert _error(browser.wait_for_css_clickable("#go")).startswith("detached: ")


def test_wait_for_any_css_names_the_match(namespace, fake) -> None:
    browser = _open(namespace)
    found = browser.wait_for_any_css([".missing", "#search"]).unwrap()
    assert found.matched_selector() == "#search"
    assert found.element().get_text().unwrap() == "search box"
    assert fake.wait_any == [([".missing", "#search"], 15000)]
    assert _error(browser.wait_for_any_css([".absent"])).startswith("timeout: ")
    assert _error(browser.wait_for_any_css([])).startswith("invalid: ")
    assert _error(browser.wait_for_any_css(["  "])).startswith("invalid: ")


def test_wait_for_count_returns_all_matches(namespace, fake) -> None:
    browser = _open(namespace)
    items = browser.wait_for_count(".item", 2).unwrap()
    assert len(items) == 3
    assert fake.wait_counts == [(".item", 2, 15000)]
    assert _error(browser.wait_for_count(".item", 5)).startswith("timeout: ")
    assert _error(browser.wait_for_count(".item", 0)).startswith("invalid: ")
    assert _error(browser.wait_for_count("  ", 1)).startswith("invalid: ")


def test_wait_until_text_contains(namespace, fake) -> None:
    browser = _open(namespace)
    box = browser.wait_for_css("#search").unwrap()
    box.wait_until_text_contains("search").unwrap()
    assert fake.wait_texts == [(100, "search", 15000)]
    assert _error(box.wait_until_text_contains("missing")).startswith("timeout: ")
    assert _error(box.wait_until_text_contains("  ")).startswith("invalid: ")


def test_wait_for_url_and_title_equals(namespace, fake) -> None:
    browser = _open(namespace)
    browser.navigate_to("http://example.test/").unwrap()
    browser.wait_for_url_equals("http://example.test/").unwrap()
    assert fake.wait_url_equals == [("http://example.test/", 15000)]
    assert _error(browser.wait_for_url_equals("http://example.test")).startswith(
        "timeout: "
    )
    browser.wait_for_title_equals("Example Domain").unwrap()
    assert fake.wait_title_equals == [("Example Domain", 15000)]
    assert _error(browser.wait_for_title_equals("Other")).startswith("timeout: ")
    assert _error(browser.wait_for_url_equals("  ")).startswith("invalid: ")
    assert _error(browser.wait_for_title_equals_within("Example Domain", 0)).startswith(
        "invalid: "
    )


# ---------------------------------------------------------------------------
# New element and browser helpers
# ---------------------------------------------------------------------------


def test_get_text_trimmed(namespace, fake) -> None:
    fake.elements["#pad"] = "  hello  \n"
    browser = _open(namespace)
    element = browser.wait_for_css("#pad").unwrap()
    assert element.get_text().unwrap() == "  hello  \n"
    assert element.get_text_trimmed().unwrap() == "hello"


def test_set_timeouts_and_execute_async_js(namespace, fake) -> None:
    browser = _open(namespace)
    browser.set_page_load_timeout(30000).unwrap()
    browser.set_script_timeout(1000).unwrap()
    browser.set_implicit_wait(500).unwrap()
    assert fake.timeouts == [
        ("page_load", 30000),
        ("script", 1000),
        ("implicit", 500),
    ]
    assert _error(browser.set_page_load_timeout(0)).startswith("invalid: ")
    assert _error(browser.set_script_timeout(-1)).startswith("invalid: ")
    assert _error(browser.set_implicit_wait(-1)).startswith("invalid: ")
    fake.async_results["return 42;"] = "42"
    result = browser.execute_async_js("return 42;", _Option.some(["a"]), 5000).unwrap()
    assert result == "42"
    assert fake.async_scripts == [("return 42;", ["a"], 5000)]
    browser.execute_async_js("return 42;", _Option.none(), 5000).unwrap()
    assert fake.async_scripts[-1] == ("return 42;", [], 5000)
    assert _error(browser.execute_async_js("  ", _Option.none(), 5000)).startswith(
        "invalid: "
    )
    assert _error(browser.execute_async_js("x", _Option.none(), 0)).startswith(
        "invalid: "
    )


def test_window_size_and_position_named_values(namespace, fake) -> None:
    browser = _open(namespace)
    size = browser.window_size().unwrap()
    assert (size.width(), size.height()) == (1280, 720)
    position = browser.window_position().unwrap()
    assert (position.x(), position.y()) == (0, 0)
    browser.set_window_rect(-100, -50, 800, 600).unwrap()
    position = browser.window_position().unwrap()
    assert (position.x(), position.y()) == (-100, -50)
    size = browser.window_size().unwrap()
    assert (size.width(), size.height()) == (800, 600)


def test_element_rect_and_attributes(namespace, fake) -> None:
    fake.rects[100] = [1, 2, 30, 40]
    fake.attrs["#search"]["data-empty"] = ""
    browser = _open(namespace)
    box = browser.wait_for_css("#search").unwrap()
    rect = box.get_rect().unwrap()
    assert (rect.x(), rect.y(), rect.width(), rect.height()) == (1, 2, 30, 40)
    pairs = box.get_attributes().unwrap()
    assert pairs == [("name", "q"), ("placeholder", "Search"), ("data-empty", "")]


def test_get_cookie_and_alias(namespace, fake) -> None:
    browser = _open(namespace)
    browser.add_cookie_full(
        "session", "abc", "example.test", "/app", True, True, 1700000000
    ).unwrap()
    assert len(browser.get_all_cookies().unwrap()) == 1
    found = browser.get_cookie("session").unwrap()
    assert found.is_some() is True
    assert found.unwrap().value() == "abc"
    assert browser.get_cookie("missing").unwrap().is_none() is True
    assert _error(browser.get_cookie("  ")).startswith("invalid: ")


def test_find_by_text(namespace, fake) -> None:
    browser = _open(namespace)
    element = browser.find_by_text("search").unwrap()
    assert element.strategy_name() == "text"
    assert element.selector_value() == "search"
    assert element.get_text().unwrap() == "search box"
    assert fake.handle_selectors[100] == "#search"
    matches = browser.find_all_by_text("o").unwrap()
    assert [item.get_text().unwrap() for item in matches] == ["search box", "go"]
    assert _error(browser.find_by_text("  ")).startswith("invalid: ")
    assert _error(browser.find_by_text("nothing")).startswith("timeout: ")


def test_debug_state_and_describe(namespace, fake) -> None:
    browser = _open(namespace)
    browser.navigate_to("http://example.test/").unwrap()
    lines = browser.debug_state().split("\n")
    assert lines == [
        "url: http://example.test/",
        "title: Example Domain",
        "windows: 1",
        "frames: 0",
        "alert: yes",
    ]
    fake.alert_present = False
    assert browser.debug_state().split("\n")[-1] == "alert: no"
    box = browser.wait_for_css("#search").unwrap()
    assert box.describe() == "<div css=#search>"


def test_file_seams_and_download_dir(namespace, fake) -> None:
    browser = _open(namespace)
    browser.screenshot_to_file("/tmp/shot.png").unwrap()
    browser.print_to_pdf("/tmp/page.pdf").unwrap()
    browser.set_download_dir("/tmp/downloads").unwrap()
    assert fake.screenshot_files == ["/tmp/shot.png"]
    assert fake.pdf_files == ["/tmp/page.pdf"]
    assert fake.download_dirs == ["/tmp/downloads"]
    assert _error(browser.screenshot_to_file("  ")).startswith("invalid: ")
    assert _error(browser.print_to_pdf("  ")).startswith("invalid: ")
    assert _error(browser.set_download_dir("  ")).startswith("invalid: ")
    fake.queue_fault("screenshot_to_file", "element")
    assert _error(browser.screenshot_to_file("/tmp/x.png")).startswith("element: ")
    fake.queue_fault("print_pdf", "unsupported")
    assert _error(browser.print_to_pdf("/tmp/x.pdf")).startswith("unsupported: ")
    fake.queue_fault("set_download_dir", "unsupported")
    assert _error(browser.set_download_dir("/tmp/d")).startswith("unsupported: ")


def test_is_stale_alert_present_and_handle_count(namespace, fake) -> None:
    browser = _open(namespace)
    box = browser.wait_for_css("#search").unwrap()
    assert box.is_stale().unwrap() is False
    fake.stale_handles.add(100)
    assert box.is_stale().unwrap() is True
    assert browser.alert_is_present().unwrap() is True
    fake.alert_present = False
    assert browser.alert_is_present().unwrap() is False
    assert browser.window_handles_count().unwrap() == 1
    browser.new_tab("http://example.test/").unwrap()
    assert browser.window_handles_count().unwrap() == 2


def test_drag_and_drop_by_offset_and_capabilities_detailed(namespace, fake) -> None:
    browser = _open(namespace)
    box = browser.wait_for_css("#search").unwrap()
    browser.drag_and_drop_by_offset(box, 12, -4).unwrap()
    assert fake.drags_by_offset == [(100, 12, -4)]
    detailed = browser.capabilities_detailed().unwrap()
    assert ("select", "true") in detailed
    assert ("cookies", "true") in detailed


# ---------------------------------------------------------------------------
# Recently added helpers
# ---------------------------------------------------------------------------


def test_is_closed_reports_the_seam_answer(namespace, fake) -> None:
    browser = _open(namespace)
    assert browser.is_closed() is False
    assert ("is_closed", 1) in [call[:2] for call in fake.calls]


def test_quit_all_reaches_the_seam(namespace, fake) -> None:
    browser = _open(namespace)
    assert browser.quit_all().is_ok()
    assert ("quit_all",) in fake.calls


def test_execute_cdp_forwards_command_and_params(namespace, fake) -> None:
    browser = _open(namespace)
    assert browser.execute_cdp("Network.enable", "{}").unwrap() == "{}"
    assert ("execute_cdp", 1, "Network.enable") in fake.calls
    assert _error(browser.execute_cdp("  ", "{}")).startswith("invalid: ")
    fake.queue_fault("execute_cdp", "element")
    assert _error(browser.execute_cdp("Page.reload", "{}")).startswith("element: ")


def test_execute_js_json_parses_the_script_result(namespace, fake) -> None:
    browser = _open(namespace)
    fake.scripts["return 1 + 1;"] = "2"
    value = browser.execute_js_json("return 1 + 1;", _Option.none()).unwrap()
    assert value is not None
    fake.queue_fault("execute_js", "element")
    assert _error(browser.execute_js_json("throw 1;", _Option.none())).startswith(
        "element: "
    )


def test_describe_page_contains_title_and_url(namespace, fake) -> None:
    browser = _open(namespace)
    browser.navigate_to("http://example.test/").unwrap()
    text = browser.describe_page().unwrap()
    assert "Example Domain" in text
    assert "http://example.test/" in text


def test_find_by_description_is_text_alias(namespace, fake) -> None:
    browser = _open(namespace)
    fake.elements["#search"] = "search box"
    element = browser.find_by_description("search").unwrap()
    assert element.get_text().unwrap() == "search box"


def test_element_screenshot_to_file_reaches_the_seam(namespace, fake) -> None:
    browser = _open(namespace)
    box = browser.wait_for_css("#search").unwrap()
    box.screenshot_to_file("/tmp/box.png").unwrap()
    assert ("element_screenshot_to_file", 100, "/tmp/box.png") in fake.calls
    assert _error(box.screenshot_to_file("  ")).startswith("invalid: ")
    fake.queue_fault("element_screenshot_to_file", "detached")
    assert _error(box.screenshot_to_file("/tmp/x.png")).startswith("detached: ")


def test_action_chain_new_verbs_reach_the_seam(namespace, fake) -> None:
    browser = _open(namespace)
    source = browser.wait_for_css("#search").unwrap()
    source.context_click().unwrap()
    source.move_to().unwrap()
    browser.pause(1).unwrap()
    assert ("context_click", 100) in fake.calls
    assert ("move_to_element", 100) in fake.calls
    assert ("pause", 1, 1000) in fake.calls


def test_config_new_getters_and_mobile(namespace) -> None:
    config = (
        namespace["config"]("chrome")
        .with_accept_insecure_certs(True)
        .with_incognito(True)
        .with_language("en-US")
        .with_binary_path("/usr/bin/chrome")
        .with_debugger_address("127.0.0.1:9222")
        .with_disable_images(True)
        .with_profile("/tmp/profile")
        .with_mobile_device("iPhone X")
    )
    assert config.accepts_insecure_certs() is True
    assert config.is_incognito() is True
    assert config.get_language().unwrap() == "en-US"
    assert config.get_binary_path().unwrap() == "/usr/bin/chrome"
    assert config.get_debugger_address().unwrap() == "127.0.0.1:9222"
    assert config.disables_images() is True
    assert config.get_profile().unwrap() == "/tmp/profile"
    assert config.get_mobile_device().unwrap() == "iPhone X"


def test_cdp_convenience_helpers(namespace, fake) -> None:
    browser = _open(namespace)
    assert browser.cdp_network_enable().unwrap() == "{}"
    assert browser.cdp_page_reload().unwrap() == "{}"


def test_accessibility_locators_forward_strategy_and_aliases(namespace, fake) -> None:
    By = namespace["By"]
    constructors = (
        ("role", "role"),
        ("label", "label"),
        ("placeholder", "placeholder"),
        ("test_id", "test_id"),
    )
    for constructor, strategy in constructors:
        by = getattr(By, constructor)("  value  ")
        assert by.strategy_name() == strategy
        assert by.selector_value() == "  value  "
    names = (
        ("role", "role"),
        ("label", "label"),
        ("placeholder", "placeholder"),
        ("testid", "test_id"),
    )
    for name, strategy in names:
        by = By.from_name("  " + name.upper() + "  ", "v").unwrap()
        assert by.strategy_name() == strategy
    browser = _open(namespace)
    for alias, strategy in (
        ("find_by_role", "role"),
        ("find_by_label", "label"),
        ("find_by_placeholder", "placeholder"),
        ("find_by_test_id", "test_id"),
    ):
        browser_calls_before = len(fake.calls)
        element = getattr(browser, alias)("  #search  ").unwrap()
        assert element.get_text().unwrap() == "search box"
        assert fake.calls[browser_calls_before][2:] == (strategy, "#search", 15000)
        assert _error(getattr(browser, alias)("   ")).startswith("invalid: ")
    for alias, strategy in (
        ("find_all_by_role", "role"),
        ("find_all_by_label", "label"),
        ("find_all_by_placeholder", "placeholder"),
        ("find_all_by_test_id", "test_id"),
    ):
        items = getattr(browser, alias)(".item").unwrap()
        assert len(items) == 3
        assert fake.calls[-1][2:] == (strategy, ".item", 15000)


def test_action_chain_is_deferred_and_preserves_order(namespace, fake) -> None:
    browser = _open(namespace)
    elements = [browser.wait_for_css("#search").unwrap() for _ in range(6)]
    target = browser.wait_for_css("#go").unwrap()
    chain = namespace["action_chain"](browser)
    chain = chain.click(elements[0])
    chain = chain.double_click(elements[1])
    chain = chain.drag_and_drop(elements[2], target)
    chain = chain.drag_and_drop_by_offset(elements[3], 12, -4)
    chain = chain.key_down("SHIFT")
    chain = chain.key_up("SHIFT")
    chain = chain.context_click(elements[4])
    chain = chain.move_to(elements[5])
    chain = chain.move_by_offset(7, -9)
    chain = chain.pause(1)
    assert [call for call in fake.calls if call[0] not in {"open", "wait_css"}] == []
    fake.calls.clear()
    chain.perform().unwrap()
    assert fake.calls == [
        ("click", 100),
        ("double_click", 100),
        ("drag_and_drop", 100, 101),
        ("drag_and_drop_offset", 100, 12, -4),
        ("key_down", 1, "SHIFT"),
        ("key_up", 1, "SHIFT"),
        ("context_click", 100),
        ("move_to_element", 100),
        ("move_by_offset", 1, 7, -9),
        ("pause", 1, 1000),
    ]


def test_action_chain_stops_at_the_first_failure(namespace, fake) -> None:
    browser = _open(namespace)
    first = browser.wait_for_css("#search").unwrap()
    last = browser.wait_for_css("#go").unwrap()
    chain = namespace["action_chain"](browser).click(first).pause(1)
    chain = chain.move_by_offset(1, 1).double_click(last)
    fake.calls.clear()
    fake.queue_fault("pause", "element")
    assert _error(chain.perform()).startswith("element: ")
    assert ("click", 100) in fake.calls
    assert ("pause", 1, 1000) in fake.calls
    assert ("move_by_offset", 1, 1, 1) not in fake.calls
    assert not any(call[0] == "double_click" for call in fake.calls)


def test_action_chain_ignores_non_positive_pause(namespace, fake) -> None:
    browser = _open(namespace)
    element = browser.wait_for_css("#search").unwrap()
    fake.calls.clear()
    chain = namespace["action_chain"](browser).pause(0)
    chain = chain.pause(-3).click(element)
    chain.perform().unwrap()
    assert fake.calls == [("click", 100)]


def test_wait_for_download_edges(namespace, fake, tmp_path) -> None:
    browser = _open(namespace)
    assert _error(browser.wait_for_download("   ", 1)).startswith("invalid: ")
    assert _error(browser.wait_for_download("file.bin", 0)).startswith("invalid: ")
    file_path = tmp_path / "ready.bin"
    file_path.write_bytes(b"data")
    assert browser.wait_for_download("  " + str(file_path) + "  ", 1).is_ok()
    folder = tmp_path / "folder.bin"
    folder.mkdir()
    assert _error(browser.wait_for_download(str(folder), 1)).startswith("timeout: ")


def test_save_and_load_session_uses_cookie_api_and_origin(
    namespace, fake, tmp_path
) -> None:
    browser = _open(namespace)
    browser.navigate_to("http://example.test/").unwrap()
    fake.cookies["sid"] = "s3cret"
    fake.cookie_details["sid"] = {
        "domain": "example.test",
        "path": "/app",
        "secure": True,
        "http_only": True,
        "expiry": 1700000000,
    }
    session = tmp_path / "session.json"
    browser.save_session(str(session)).unwrap()
    script, args = fake.ran_scripts[-1]
    assert args == [
        "sid",
        "s3cret",
        "example.test",
        "/app",
        "true",
        "true",
        "1700000000",
        "",
    ]
    assert "document.cookie" not in script
    assert "location.origin" in script
    assert "localStorage" in script and "sessionStorage" in script
    saved = (
        '{"origin":"http://example.test","cookies":[{"name":"sid",'
        '"value":"s3cret","domain":"example.test","path":"/app",'
        '"secure":true,"httpOnly":true,"expiry":1700000000,"sameSite":""}],'
        '"localStorage":{"k":"v"},"sessionStorage":{"s":"w"}}'
    )
    fake.scripts[script] = saved
    browser.save_session(str(session)).unwrap()
    assert session.read_text(encoding="utf-8") == saved
    fake.cookies.clear()
    fake.cookie_details.clear()
    fake.calls.clear()
    browser.load_session(str(session)).unwrap()
    assert fake.cookies["sid"] == "s3cret"
    assert fake.cookie_details["sid"] == {
        "domain": "example.test",
        "path": "/app",
        "secure": True,
        "http_only": True,
        "expiry": 1700000000,
    }
    restored = [item for item in fake.calls if item[0] == "execute_js"]
    assert any(
        "localStorage.setItem" in item[2] and '{"k":"v"}' in item[3][0]
        for item in restored
    )
    assert any(
        "sessionStorage.setItem" in item[2] and '{"s":"w"}' in item[3][0]
        for item in restored
    )
    assert _error(browser.save_session("   ")).startswith("invalid: ")
    assert _error(browser.load_session("   ")).startswith("invalid: ")
    assert browser.load_session(str(tmp_path / "missing.json")).is_err()
    legacy = tmp_path / "legacy.json"
    legacy.write_text('{"cookies":"sid=1"}', encoding="utf-8")
    assert "old cookie string format" in _error(browser.load_session(str(legacy)))
    not_array = tmp_path / "not-array.json"
    not_array.write_text('{"cookies":42}', encoding="utf-8")
    assert "must be an array" in _error(browser.load_session(str(not_array)))
    nameless = tmp_path / "nameless.json"
    nameless.write_text('{"cookies":[{"value":"x"}]}', encoding="utf-8")
    assert "no name" in _error(browser.load_session(str(nameless)))
    broken = tmp_path / "broken.json"
    broken.write_text("not json", encoding="utf-8")
    assert browser.load_session(str(broken)).is_err()
    browser.navigate_to("http://other.test/").unwrap()
    message = _error(browser.load_session(str(session)))
    assert message.startswith("invalid: ")
    assert "http://example.test" in message and "http://other.test" in message


def test_wait_for_ajax_propagates_script_errors(namespace, fake) -> None:
    browser = _open(namespace)
    ajax_script = "if(window.jQuery){return window.jQuery.active;} return 0;"
    fake.scripts[ajax_script] = "0"
    assert browser.wait_for_ajax(1).is_ok()
    fake.queue_fault("execute_js", "element")
    assert _error(browser.wait_for_ajax(1)).startswith("element: ")
    assert _error(browser.wait_for_ajax(0)).startswith("invalid: ")


def test_wait_for_network_idle_requires_stable_resource_count(namespace, fake) -> None:
    browser = _open(namespace)
    assert browser.wait_for_network_idle(1).is_ok()
    script = fake.ran_scripts[-1][0]
    fake.scripts[script] = "busy"
    assert _error(browser.wait_for_network_idle(1)).startswith("timeout: ")
    fake.queue_fault("execute_js", "detached")
    assert _error(browser.wait_for_network_idle(1)).startswith("detached: ")
    assert _error(browser.wait_for_network_idle(0)).startswith("invalid: ")


def test_wait_for_js_true_polls_and_keeps_last_result(namespace, fake) -> None:
    browser = _open(namespace)
    script = "return window.ready === true;"
    fake.scripts[script] = "true"
    assert browser.wait_for_js_true(script, _Option.none()).is_ok()
    fake.scripts[script] = "1"
    assert browser.wait_for_js_true_within(script, _Option.none(), 1).is_ok()
    fake.scripts[script] = "false"
    message = _error(browser.wait_for_js_true_within(script, _Option.none(), 1))
    assert message.startswith("timeout: ")
    assert "false" in message
    fake.scripts[script] = "maybe"
    assert "maybe" in _error(browser.wait_for_js_true_within(script, _Option.none(), 1))
    fake.calls.clear()
    script_args = "return arguments[0] === 'yes' && true;"
    fake.scripts[script_args] = "true"
    assert browser.wait_for_js_true_within(
        script_args, _Option.some(["yes"]), 1
    ).is_ok()
    call = [item for item in fake.calls if item[0] == "execute_js"][-1]
    assert call[3] == ["yes"]
    fake.scripts[script] = "true"
    fake.queue_fault("execute_js", "timeout")
    assert browser.wait_for_js_true_within(script, _Option.none(), 1).is_ok()
    fake.queue_fault("execute_js", "invalid")
    assert _error(
        browser.wait_for_js_true_within(script, _Option.none(), 1)
    ).startswith("invalid: ")
    assert _error(browser.wait_for_js_true_within("   ", _Option.none(), 1)).startswith(
        "invalid: "
    )
    assert _error(
        browser.wait_for_js_true_within(script, _Option.none(), 0)
    ).startswith("invalid: ")


def test_cdp_decimal_precision_firefox_and_capability(namespace, fake) -> None:
    browser = _open(namespace)
    assert (
        browser.cdp_emulate_device_ex(390, 844, "1.5", False, 'Pixel "X"').unwrap()
        == "{}"
    )
    assert (
        browser.cdp_set_geolocation_precise("37.7749", "-122.4194", "12.5").unwrap()
        == "{}"
    )
    assert fake.cdp_calls[-2:] == [
        (
            "Emulation.setDeviceMetricsOverride",
            '{"width":390,"height":844,"deviceScaleFactor":1.5,'
            '"mobile":false,"userAgent":"Pixel \\"X\\""}',
        ),
        (
            "Emulation.setGeolocationOverride",
            '{"latitude":37.7749,"longitude":-122.4194,"accuracy":12.5}',
        ),
    ]
    assert browser.supports("cdp") is True
    for scale in ("0", "-1.5", "1.5.2", "abc", "1.", ""):
        assert _error(
            browser.cdp_emulate_device_ex(390, 844, scale, True, "")
        ).startswith("invalid: ")
    assert _error(browser.cdp_emulate_device_ex(0, 844, "1", True, "")).startswith(
        "invalid: "
    )
    for lat, lon, accuracy in (
        ("abc", "0", "1"),
        ("0", "1.2.3", "1"),
        ("0", "0", "-1"),
        ("0", "0", "5."),
    ):
        assert _error(
            browser.cdp_set_geolocation_precise(lat, lon, accuracy)
        ).startswith("invalid: ")
    firefox = _open(namespace, "firefox")
    assert firefox.supports("cdp") is False
    assert "unsupported" in _error(firefox.execute_cdp("Page.reload", "{}"))
    edge = _open(namespace, "edge")
    assert edge.supports("cdp") is True


def test_with_frame_and_with_window_restore_context(namespace, fake) -> None:
    browser = _open(namespace)
    result = namespace["_Result"]
    browser.with_frame(2, lambda: result.from_ok(None)).unwrap()
    assert fake.frames_switched == [2]
    assert fake.default_content_calls == 1
    message = _error(
        browser.with_frame(3, lambda: result.from_err("element: op failed"))
    )
    assert message.startswith("element: ")
    assert fake.frames_switched == [2, 3]
    assert fake.default_content_calls == 2
    before = fake.default_content_calls
    assert _error(browser.with_frame(-1, lambda: result.from_ok(None))).startswith(
        "invalid: "
    )
    assert fake.default_content_calls == before
    fake.queue_fault("default_content", "element")
    assert _error(browser.with_frame(4, lambda: result.from_ok(None))).startswith(
        "element: "
    )
    handles = browser.window_handles().unwrap()
    second = browser.new_tab("http://example.test/").unwrap()
    first = handles[0]
    browser.with_window(first, lambda: result.from_ok(None)).unwrap()
    assert fake.current_window_id == second.handle_id()
    assert fake.window_switches[-2:] == [first.handle_id(), second.handle_id()]
    message = _error(
        browser.with_window(first, lambda: result.from_err("element: op failed"))
    )
    assert message.startswith("element: ")
    assert fake.current_window_id == second.handle_id()


def test_find_retry_refind_and_retry_action(namespace, fake) -> None:
    browser = _open(namespace)
    By = namespace["By"]
    fake.queue_fault("find", "timeout")
    fake.queue_fault("find", "timeout")
    element = browser.find_retry(By.css("#search"), 4, 2).unwrap()
    assert element.get_text().unwrap() == "search box"
    assert len([item for item in fake.calls if item[0] == "find"]) == 3
    fake.calls.clear()
    fake.queue_fault("find", "element")
    assert _error(browser.find_retry(By.css("#search"), 4, 2)).startswith("element: ")
    assert len([item for item in fake.calls if item[0] == "find"]) == 1
    assert _error(browser.find_retry(By.css("#search"), 0, 2)).startswith("invalid: ")
    assert _error(browser.find_retry(By.css("#search"), 2, 0)).startswith("invalid: ")
    element = browser.wait_for_css("#search").unwrap()
    again = browser.refind(element).unwrap()
    assert again.get_text().unwrap() == "search box"
    fake.calls.clear()
    fake.queue_fault("click", "detached")
    outcome = browser.retry_action(By.css("#search"), 3, 2, lambda node: node.click())
    assert outcome.is_ok(), outcome.unwrap_err()
    assert len(fake.clicked) == 1
    assert len([item for item in fake.calls if item[0] == "find"]) == 2
    fake.queue_fault("click", "element")
    assert _error(
        browser.retry_action(By.css("#search"), 3, 2, lambda node: node.click())
    ).startswith("element: ")
    assert _error(
        browser.retry_action(By.css("#search"), 0, 2, lambda node: node.click())
    ).startswith("invalid: ")


def test_shadow_locator_walks_open_shadow_roots(namespace, fake) -> None:
    browser = _open(namespace)
    By = namespace["By"]
    fake.shadow_children["#search"] = {
        "button": ["Shadow button"],
        ".row": ["r1", "r2"],
        "inner-host": ["inner"],
    }
    fake.shadow_children["#search >>> inner-host"] = {"button": ["Nested"]}
    element = browser.find(By.shadow("#search >>> button")).unwrap()
    assert element.get_text().unwrap() == "Shadow button"
    assert element.strategy_name() == "shadow"
    assert element.selector_value() == "#search >>> button"
    nested = browser.find(By.shadow("#search >>> inner-host >>> button")).unwrap()
    assert nested.get_text().unwrap() == "Nested"
    rows = browser.find_all(By.shadow("#search >>> .row")).unwrap()
    assert [row.get_text().unwrap() for row in rows] == ["r1", "r2"]
    assert By.from_name("shadow_css", "a >>> b").unwrap().strategy_name() == "shadow"
    for bad in ("   ", " >>> button", "host >>>   ", "only-one"):
        assert _error(browser.find(By.shadow(bad))).startswith("invalid: ")
    base = browser.wait_for_css("#go").unwrap()
    fake.children["101:host"] = ["host"]
    fake.shadow_children["host"] = {"button": ["Base shadow"]}
    scoped = base.find(By.shadow("host >>> button")).unwrap()
    assert scoped.get_text().unwrap() == "Base shadow"
    fake.queue_fault("shadow_root", "element")
    assert _error(browser.find(By.shadow("#search >>> button"))).startswith("element: ")


def test_console_errors_and_failed_requests(namespace, fake) -> None:
    browser = _open(namespace)
    fake.logs = [
        "SEVERE\tUncaught TypeError: boom",
        "INFO\tsome note",
        "ERROR\trequest failed",
        "WARNING\tcareful",
    ]
    assert browser.console_errors().unwrap() == [
        "Uncaught TypeError: boom",
        "request failed",
    ]
    fake.logs = [
        'INFO\t{"message":{"method":"Network.responseReceived","params":'
        '{"response":{"url":"http://example.test/missing","status":404}}}}',
        'INFO\t{"message":{"method":"Network.responseReceived","params":'
        '{"response":{"url":"http://example.test/ok","status":200}}}}',
        "INFO\tnot json",
    ]
    assert browser.failed_requests().unwrap() == ["404 http://example.test/missing"]
    fake.logs = ["SEVERE\tnew error"]
    assert browser.wait_for_console_error(1).unwrap() == "new error"
    fake.queue_fault("get_log", "element")
    assert _error(browser.console_errors()).startswith("element: ")
    assert _error(browser.wait_for_console_error(0)).startswith("invalid: ")
    fake.logs = ["INFO\tcalm"]
    assert _error(browser.wait_for_console_error(1)).startswith("timeout: ")


def test_seam_names_match_docs_translator_fake_and_module() -> None:
    pattern = r"__selenium_[a-z0-9_]+"
    used = set(re.findall(pattern, SELENIUM_SOURCE.read_text(encoding="utf-8")))
    docs = set(
        re.findall(pattern, (ROOT / "docs" / "stdlib.md").read_text(encoding="utf-8"))
    )
    host = {
        name
        for name in translator_module._FS_HOST_FUNCTIONS
        if name.startswith("__selenium_")
    }
    installed: dict = {"_Result": translator_module._Result}
    install_into_namespace(installed, FakeBrowser())
    fake = {name for name in installed if name.startswith("__selenium_")}
    assert used == host
    assert used == fake
    assert used == docs, f"docs seam list differs: {sorted(used ^ docs)}"


def test_find_text_mode_binds_element_and_elements(monkeypatch) -> None:
    class InvalidSelectorException(Exception):
        pass

    class TimeoutException(Exception):
        pass

    class StaleElementReferenceException(Exception):
        pass

    class By:
        XPATH = "xpath"

    class EC:
        @staticmethod
        def presence_of_element_located(locator):
            return ("one", locator)

        @staticmethod
        def presence_of_all_elements_located(locator):
            return ("all", locator)

    seen = []

    class WebDriverWait:
        def __init__(self, driver, seconds):
            self.driver = driver
            self.seconds = seconds

        def until(self, condition):
            seen.append(condition)
            return "Element" if condition[0] == "one" else ["A", "B"]

    monkeypatch.setattr(
        translator_module,
        "_selenium_wait_imports",
        lambda: (
            InvalidSelectorException,
            TimeoutException,
            StaleElementReferenceException,
            By,
            EC,
            WebDriverWait,
        ),
    )
    monkeypatch.setattr(
        translator_module,
        "_SELENIUM_BROWSERS",
        {7: {"driver": object(), "elements": {}}},
    )
    monkeypatch.setattr(translator_module, "_SELENIUM_NEXT_HANDLE", [0])

    one = translator_module._selenium_find_text_mode(7, " Save ", 100, False, True)
    assert one.is_ok()
    handle = one.unwrap()
    assert translator_module._SELENIUM_BROWSERS[7]["elements"][handle] == "Element"

    many = translator_module._selenium_find_text_mode(7, "Save", 100, True, True)
    assert many.is_ok()
    handles = many.unwrap()
    assert [
        translator_module._SELENIUM_BROWSERS[7]["elements"][item]
        for item in handles
    ] == ["A", "B"]
    assert [condition[0] for condition in seen] == ["one", "all"]


def test_host_exit_cleanup_quits_remaining_browsers(monkeypatch) -> None:
    class Driver:
        def __init__(self) -> None:
            self.quits = 0

        def quit(self) -> None:
            self.quits += 1
            raise RuntimeError("already gone")

    first, second = Driver(), Driver()
    monkeypatch.setattr(translator_module, "_SELENIUM_BROWSERS", {})
    translator_module._SELENIUM_BROWSERS[9001] = {
        "driver": first,
        "kind": "chrome",
        "elements": {},
    }
    translator_module._SELENIUM_BROWSERS[9002] = {
        "driver": second,
        "kind": "firefox",
        "elements": {},
    }
    translator_module._selenium_close_remaining_browsers()
    assert translator_module._SELENIUM_BROWSERS == {}
    assert first.quits == 1 and second.quits == 1
    translator_module._selenium_close_remaining_browsers()
    assert first.quits == 1 and second.quits == 1


def test_host_exit_cleanup_registers_once(monkeypatch) -> None:
    calls: list = []
    monkeypatch.setattr(
        translator_module.atexit, "register", lambda function: calls.append(function)
    )
    monkeypatch.setattr(translator_module, "_SELENIUM_EXIT_CLEANUP_REGISTERED", [False])
    translator_module._selenium_register_exit_cleanup()
    translator_module._selenium_register_exit_cleanup()
    assert calls == [translator_module._selenium_close_remaining_browsers]


def test_diagnose_truncates_long_html_and_survives_seam_faults(namespace, fake) -> None:
    browser = _open(namespace)
    long_html = "<html>" + ("a" * 500) + "</html>"
    fake.pages["http://example.test/"] = long_html
    browser.navigate_to("http://example.test/").unwrap()
    text = browser.diagnose("step failed")
    assert text.startswith(
        "step failed\nurl: http://example.test/\ntitle: Example Domain\nsnippet: "
    )
    assert len(text.split("snippet: ", 1)[1]) == 240
    fake.queue_fault("current_url", "element")
    fake.queue_fault("get_title", "element")
    fake.queue_fault("html", "element")
    assert browser.diagnose("broken") == "broken\nurl: \ntitle: \nsnippet: "


def test_cdp_typed_helpers_format_parameters(namespace, fake) -> None:
    browser = _open(namespace)
    assert browser.cdp_network_disable().unwrap() == "{}"
    assert browser.cdp_dom_enable().unwrap() == "{}"
    assert browser.cdp_runtime_enable().unwrap() == "{}"
    assert browser.cdp_page_enable().unwrap() == "{}"
    assert browser.cdp_emulate_device(390, 844, 3).unwrap() == "{}"
    assert browser.cdp_set_geolocation(51, -1, 5).unwrap() == "{}"
    assert browser.cdp_set_throttle(5000, 1000, 50).unwrap() == "{}"
    assert fake.cdp_calls == [
        ("Network.disable", "{}"),
        ("DOM.enable", "{}"),
        ("Runtime.enable", "{}"),
        ("Page.enable", "{}"),
        (
            "Emulation.setDeviceMetricsOverride",
            '{"width":390,"height":844,"deviceScaleFactor":3,"mobile":true}',
        ),
        (
            "Emulation.setGeolocationOverride",
            '{"latitude":51,"longitude":-1,"accuracy":5}',
        ),
        (
            "Network.emulateNetworkConditions",
            '{"offline":false,"downloadThroughput":5000,"uploadThroughput":1000,"latency":50}',
        ),
    ]


def test_host_locator_escaping_helpers() -> None:
    assert _selenium_xpath_literal('a"b') == "'a\"b'"
    assert _selenium_xpath_literal("a'b") == '"a\'b"'
    assert _selenium_xpath_literal("a\"b'c") == "concat('a\"b', \"'\", 'c')"
    assert _selenium_css_attr_literal('a"b\\c\nd') == r'"a\"b\\c\a d"'


def test_switch_frame_by_element_and_shadow_roots(namespace, fake) -> None:
    browser = _open(namespace)
    frame_element = browser.wait_for_css("#search").unwrap()
    frame = browser.switch_to_frame_by_element(frame_element).unwrap()
    assert frame.frame_index() == 0
    assert ("switch_frame_by_element", 1, 100) in fake.calls
    fake.queue_fault("switch_frame_by_element", "detached")
    assert _error(browser.switch_to_frame_by_element(frame_element)).startswith(
        "detached: "
    )
    host = browser.wait_for_css("#go").unwrap()
    shadow = browser.get_shadow_root(host).unwrap()
    assert shadow.get_text().unwrap() == "shadow"
    all_roots = browser.get_shadow_root_all(host).unwrap()
    assert len(all_roots) == 1
    fake.queue_fault("shadow_root", "element")
    assert _error(browser.get_shadow_root(host)).startswith("element: ")


# ---------------------------------------------------------------------------
# New text, accessibility, script bridge, cookie and context helpers
# ---------------------------------------------------------------------------


def test_text_and_a11y_locators_and_helpers(namespace, fake) -> None:
    browser = _open(namespace)
    By = namespace["By"]
    fake.elements["#save"] = "Save"
    by = By.text("  Save  ")
    assert by.strategy_name() == "text_exact"
    assert by.selector_value() == "  Save  "
    assert browser.find(By.text("Save")).unwrap().get_text().unwrap() == "Save"
    assert browser.find(By.text("Save")).unwrap().selector_value() == "Save"
    assert browser.find_by_text_exact("Save").unwrap().selector_value() == "Save"
    assert _error(browser.find_by_text_exact("Sav")).startswith("timeout: ")
    assert browser.find_by_text_matches("Sa.e").unwrap().selector_value() == "Sa.e"
    assert _error(browser.find_by_text_matches("[")).startswith("invalid: ")
    assert len(browser.find_all_by_text_exact("Save").unwrap()) == 1
    assert len(browser.find_all_by_text_matches("^S.ve$").unwrap()) == 1
    assert namespace["by_text"]("Save").strategy_name() == "text_exact"
    assert namespace["by_role_name"]("button", "Go").selector_value() == "button\tGo"
    assert (
        By.from_name("role_name", "button\tGo").unwrap().strategy_name() == "role_name"
    )
    assert _error(By.from_name("role_name", "button")).startswith("invalid: ")
    fake.a11y_roles["#search"] = "searchbox"
    fake.a11y_names["#search"] = "Search box"
    found = browser.find_by_role_name("searchbox", "Search box").unwrap()
    assert found.get_text().unwrap() == "search box"
    assert found.get_aria_role().unwrap() == "searchbox"
    assert found.get_accessible_name().unwrap() == "Search box"
    assert found.get_attribute("role").is_err()
    role_names = browser.find_all_by_role_name("searchbox", "Search box").unwrap()
    assert len(role_names) == 1
    assert browser.find_by_role_name("searchbox", "Other").is_err()
    fake.aria_lines = ['- button "Go"', '- textbox "Search"']
    assert browser.aria_snapshot().unwrap() == fake.aria_lines


def test_script_bridge_element_and_typed_args(namespace, fake) -> None:
    browser = _open(namespace)
    element = browser.wait_for_css("#search").unwrap()
    assert (
        element.execute_js("return arguments[0].id;", _Option.some(["x"])).unwrap()
        == ""
    )
    assert fake.js_element_calls[-1] == (element.slot, "return arguments[0].id;", ["x"])
    fake.scripts["return JSON.stringify(arguments);"] = '[1,true,{"a":2}]'
    assert (
        browser.execute_js_typed(
            "return JSON.stringify(arguments);", '[1, true, {"a": 2}]'
        ).unwrap()
        == '[1,true,{"a":2}]'
    )
    assert fake.js_typed_calls[-1][2] == [1, True, {"a": 2}]
    assert element.execute_js_typed(
        "return JSON.stringify(arguments);", '["x", 2]'
    ).is_ok()
    assert fake.js_element_typed_calls[-1][2] == ["x", 2]
    assert _error(browser.execute_js_typed("return 1;", "not json")).startswith(
        "invalid: "
    )
    assert _error(browser.execute_js_typed("return 1;", "{}")).startswith("invalid: ")
    assert _error(browser.execute_js_typed("   ", "[]")).startswith("invalid: ")
    assert _error(element.execute_js("   ", _Option.none())).startswith("invalid: ")
    fake.queue_fault("execute_js_element", "detached")
    assert _error(element.execute_js("return 1;", _Option.none())).startswith(
        "detached: "
    )


def test_cookie_same_site_escaping_redaction_and_multi_session(
    namespace, fake, tmp_path
) -> None:
    browser = _open(namespace)
    browser.navigate_to("http://example.test/").unwrap()
    browser.add_cookie_same_site(
        "sid", "a\tb\nc", "example.test", "/", True, False, 0, "lax"
    ).unwrap()
    assert fake.cookie_details["sid"]["same_site"] == "Lax"
    cookies = browser.cookies().unwrap()
    assert cookies[0].value() == "a\tb\nc"
    assert cookies[0].same_site() == "Lax"
    hidden = cookies[0].redacted()
    assert hidden.value() == "<redacted>"
    assert cookies[0].value() == "a\tb\nc"
    assert namespace["redact_cookie"](cookies[0]).value() == "<redacted>"
    assert browser.cookies_redacted().unwrap()[0].value() == "<redacted>"
    assert _error(
        browser.add_cookie_same_site("bad", "v", "", "", False, False, 0, "sometimes")
    ).startswith("invalid: ")
    assert _error(
        browser.add_cookie_same_site("", "v", "", "", False, False, 0, "Lax")
    ).startswith("invalid: ")
    # Session round trip keeps SameSite and writes with private permissions.
    single = tmp_path / "single.json"
    saved_doc = json.dumps(
        {
            "origin": "http://example.test",
            "cookies": [
                {
                    "name": "sid",
                    "value": "a\tb\nc",
                    "domain": "example.test",
                    "path": "/",
                    "secure": True,
                    "httpOnly": False,
                    "expiry": 0,
                    "sameSite": "Lax",
                }
            ],
            "localStorage": {"k": "v"},
            "sessionStorage": {},
        }
    )
    browser.save_session(str(single)).unwrap()
    snapshot_script = fake.ran_scripts[-1][0]
    fake.scripts[snapshot_script] = saved_doc
    browser.save_session(str(single)).unwrap()
    assert (tmp_path / "single.json").read_text(encoding="utf-8") == saved_doc
    assert str(single) in fake.private_files
    fake.cookies.clear()
    fake.cookie_details.clear()
    browser.load_session(str(single)).unwrap()
    assert fake.cookies["sid"] == "a\tb\nc"
    assert fake.cookie_details["sid"]["same_site"] == "Lax"
    # Multi-origin session stores one snapshot per url and restores each page.
    multi = tmp_path / "multi.json"
    fake.scripts[snapshot_script] = json.dumps(
        {
            "origin": "http://example.test",
            "cookies": [],
            "localStorage": {"k": "v"},
            "sessionStorage": {},
        }
    )
    browser.save_session_multi(
        str(multi), ["http://example.test/a", "http://example.test/b"]
    ).unwrap()
    saved = multi.read_text(encoding="utf-8")
    assert "polyglot-session-multi" in saved
    assert saved.count("http://example.test/") >= 2
    fake.visited.clear()
    browser.load_session(str(multi)).unwrap()
    assert fake.visited == ["http://example.test/a", "http://example.test/b"]
    assert _error(browser.save_session_multi("   ", ["http://x.test"])).startswith(
        "invalid: "
    )
    assert _error(browser.save_session_multi(str(multi), [])).startswith("invalid: ")


def test_release_trace_block_urls_prompt_and_error_info(namespace, fake) -> None:
    config = namespace["config"]("chrome").with_unhandled_prompt("dismiss")
    assert config.get_unhandled_prompt().unwrap() == "dismiss"
    browser = namespace["open_with_config"](config).unwrap()
    assert fake.unhandled_prompt == "dismiss"
    assert _error(
        namespace["open_with_config"](
            namespace["config"]("chrome").with_unhandled_prompt("explode")
        )
    ).startswith("invalid: ")
    element = browser.wait_for_css("#search").unwrap()
    browser.navigate_to("http://example.test/").unwrap()
    element = browser.wait_for_css("#search").unwrap()
    element.click().unwrap()
    actions = browser.recent_actions(20).unwrap()
    assert any("goto http://example.test/" in item for item in actions)
    assert any("click" in item for item in actions)
    element.release().unwrap()
    assert fake.released[-1] == element.slot
    assert _error(element.execute_js("return 1;", _Option.none())).startswith(
        "detached: "
    )
    browser.release_all_elements().unwrap()
    assert fake.released_all[-1] == 1
    browser.block_urls(["*://ads.example/*"]).unwrap()
    assert fake.blocked_urls[-1] == ["*://ads.example/*"]
    assert _error(browser.block_urls([])).startswith("invalid: ")
    assert browser.supports("url_blocking") is True
    assert browser.supports("console_logs") is True
    fake.queue_fault("block_urls", "unsupported")
    assert _error(browser.block_urls(["*://x/*"])).startswith("unsupported: ")
    info = namespace["error_info"]("timeout: no element matched")
    assert info.kind() == "timeout"
    assert info.detail() == "no element matched"
    assert info.is_retryable() is True
    assert namespace["error_detail"]("element: bad: worse") == "bad: worse"
    assert namespace["is_retryable_error"]("intercepted") is True
    assert namespace["error_info"]("element: no: x").is_retryable() is False


def test_frames_path_restore_named_and_click_navigation(namespace, fake) -> None:
    browser = _open(namespace)
    browser.navigate_to("http://example.test/").unwrap()
    frame = browser.switch_to_frame(1).unwrap()
    assert frame.saved_path() == "i:1"
    assert frame.depth() == 1
    assert browser.frame_depth().unwrap() == 1
    assert browser.frame_path().unwrap() == "i:1"
    browser.switch_to_frame(2).unwrap()
    assert browser.frame_path().unwrap() == "i:1\ni:2"
    frame.restore().unwrap()
    assert browser.frame_path().unwrap() == "i:1"
    named = browser.switch_to_frame_by_name("inner").unwrap()
    assert named.saved_path() == "i:1\nn:inner"
    assert fake.named_frames_switched[-1] == "inner"
    assert browser.restore_frame_path("i:1\nn:inner").unwrap() == 2
    assert _error(browser.restore_frame_path("bogus")).startswith("invalid: ")
    before = browser.frame_path().unwrap()
    result = namespace["_Result"]
    browser.with_frame(3, lambda: result.from_ok(None)).unwrap()
    assert browser.frame_path().unwrap() == before
    by_element = browser.switch_to_frame_by_element(
        browser.wait_for_css("#search").unwrap()
    ).unwrap()
    assert by_element.frame_index() == 0
    assert browser.frame_path().unwrap().endswith("i:0")
    # Navigation-aware click and wait.
    element = browser.wait_for_css("#go").unwrap()
    element.click_and_wait_navigation(1).unwrap()
    assert fake.nav_clicks[-1] == element.slot
    assert fake.visited[-1] == "http://fake/navigated"
    fake.navigate_on_click = False
    element = browser.wait_for_css("#go").unwrap()
    assert _error(element.click_and_wait_navigation(1)).startswith("timeout: ")
    assert _error(element.click_and_wait_navigation(0)).startswith("invalid: ")
    assert browser.wait_for_navigation("http://other.test/", 1).is_ok()
    assert _error(browser.wait_for_navigation(fake.visited[-1], 1)).startswith(
        "timeout: "
    )


def test_value_settled_element_waits_and_multi_upload(namespace, fake) -> None:
    browser = _open(namespace)
    element = browser.wait_for_css("#search").unwrap()
    fake.attrs["#search"]["data-state"] = "done"
    element.wait_until_attribute("data-state", "done", 1).unwrap()
    element.wait_until_attribute_contains("data-state", "on", 1).unwrap()
    assert _error(element.wait_until_attribute("data-state", "no", 1)).startswith(
        "timeout: "
    )
    fake.properties["#search"] = {"checked": "true"}
    element.wait_until_property("checked", "true", 1).unwrap()
    assert _error(element.wait_until_property("checked", "false", 1)).startswith(
        "timeout: "
    )
    fake.styles["#search"] = {"color": "red"}
    element.wait_until_css_value("color", "red", 1).unwrap()
    assert _error(element.wait_until_css_value("color", "blue", 1)).startswith(
        "timeout: "
    )
    # Capture generated scripts from a first timed-out call, then seed results.
    assert _error(browser.wait_for_value("#search", "v", 1)).startswith("timeout: ")
    value_script = fake.ran_scripts[-1][0]
    fake.scripts[value_script] = "v"
    browser.wait_for_value("#search", "v", 1).unwrap()
    assert _error(browser.wait_for_css_settled_within("#search", 1)).startswith(
        "timeout: "
    )
    settled_script = fake.ran_scripts[-1][0]
    fake.scripts[settled_script] = "0,0,10,10"
    settled = browser.wait_for_css_settled_within("#search", 2).unwrap()
    assert settled.get_text().unwrap() == "search box"
    assert _error(browser.wait_for_css_settled_within("#missing", 2)).startswith(
        "timeout: "
    )
    element.upload_files(["a.txt", "b.txt"]).unwrap()
    assert fake.upload_groups[-1][1] == ["a.txt", "b.txt"]
    assert fake.uploaded[-2:] == [(element.slot, "a.txt"), (element.slot, "b.txt")]
    assert _error(element.upload_files([])).startswith("invalid: ")
    assert _error(element.upload_files(["a.txt", "   "])).startswith("invalid: ")


# ---------------------------------------------------------------------------
# Support matrix, deadlines, retry reports, diagnostics and new helpers
# ---------------------------------------------------------------------------


def test_support_matrix_and_feature_levels(namespace, fake) -> None:
    support_level = namespace["support_level"]
    assert support_level("chrome", "url_blocking") == "full"
    assert support_level("firefox", "block_urls") == "unsupported"
    assert support_level("firefox", "console_logs") == "partial"
    assert support_level("edge", "cdp") == "full"
    assert support_level("chrome", "not-a-feature") == "unknown"
    assert support_level("safari", "cookies") == "unknown"
    rows = namespace["support_matrix"]()
    assert len(rows) == 45
    firefox_block = [
        row
        for row in rows
        if row.browser() == "firefox" and row.feature() == "url_blocking"
    ]
    assert len(firefox_block) == 1
    assert firefox_block[0].level() == "unsupported"
    assert "Chromium only" in firefox_block[0].note()
    chrome = _open(namespace, "chrome")
    firefox_browser = _open(namespace, "firefox")
    assert chrome.feature_support("network_idle") == "full"
    assert firefox_browser.feature_support("network_idle") == "partial"
    assert firefox_browser.supports("url_blocking") is False


def test_deadline_shared_waits_and_retry_until(namespace, fake) -> None:
    browser = _open(namespace)
    assert _error(namespace["deadline"](0)).startswith("invalid: ")
    assert _error(namespace["deadline_from_ms"](0)).startswith("invalid: ")
    until = namespace["deadline"](2).unwrap()
    assert until.remaining_ms() > 0
    assert until.remaining_sec() >= 1
    assert until.is_expired() is False
    found = browser.wait_for_css_until(
        "#search", namespace["deadline"](2).unwrap()
    ).unwrap()
    assert found.get_text().unwrap() == "search box"
    browser.wait_for_url_contains_until(
        "example", namespace["deadline"](2).unwrap()
    ).unwrap()
    browser.wait_for_title_contains_until(
        "Example", namespace["deadline"](2).unwrap()
    ).unwrap()
    fake.scripts["return true;"] = "true"
    browser.wait_for_js_true_until(
        "return true;", _Option.none(), namespace["deadline"](2).unwrap()
    ).unwrap()
    expired = namespace["deadline_from_ms"](25).unwrap()
    time.sleep(0.04)
    assert expired.is_expired() is True
    assert _error(browser.wait_for_css_until("#search", expired)).startswith(
        "timeout: "
    )
    fake.queue_fault("find", "timeout")
    retried = browser.find_retry_until(
        namespace["by_css"]("#go"), 3, namespace["deadline"](2).unwrap()
    ).unwrap()
    assert retried.get_text().unwrap() == "go"
    fake.queue_fault("click", "intercepted")
    element = browser.wait_for_css("#go").unwrap()
    browser.retry_action_until(
        namespace["by_css"]("#go"),
        3,
        namespace["deadline"](2).unwrap(),
        lambda node: node.click(),
    ).unwrap()
    assert fake.clicked[-1] == element.slot


def test_retry_policy_and_report(namespace, fake) -> None:
    browser = _open(namespace)
    policy = namespace["retry_policy"](3, 2).with_delay(0, 0)
    assert policy.max_attempts() == 3
    assert policy.total_sec() == 2
    assert policy.initial_delay_ms() == 0
    assert policy.max_delay_ms() == 0
    assert _error(
        browser.retry_action_report(
            namespace["by_css"]("#go"),
            namespace["retry_policy"](0, 1),
            lambda node: node.click(),
        )
    ).startswith("invalid: ")
    assert _error(
        browser.retry_action_report(
            namespace["by_css"]("#go"),
            namespace["retry_policy"](2, 1).with_delay(10, 5),
            lambda node: node.click(),
        )
    ).startswith("invalid: ")
    fake.queue_fault("find", "timeout")
    report = browser.retry_action_report(
        namespace["by_css"]("#go"), policy, lambda node: node.click()
    ).unwrap()
    assert report.succeeded() is True
    assert report.attempts() == 2
    assert report.last_error() == ""
    assert report.elapsed_ms() >= 0
    assert report.message().startswith("succeeded after 2 attempt(s)")
    fake.queue_fault("click", "element")
    failed = browser.retry_action_report(
        namespace["by_css"]("#go"), policy, lambda node: node.click()
    ).unwrap()
    assert failed.succeeded() is False
    assert failed.attempts() == 1
    assert failed.last_error().startswith("element: ")
    assert failed.error_info().kind() == "element"
    assert failed.error_info().is_retryable() is False
    assert "failed after 1 attempt(s)" in failed.message()
    browser.retry_action_with_policy(
        namespace["by_css"]("#go"),
        namespace["retry_policy"](1, 1).with_delay(0, 0),
        lambda node: node.click(),
    ).unwrap()


def test_diagnostics_bundle_writes_private_artifacts(namespace, fake, tmp_path) -> None:
    browser = _open(namespace)
    browser.navigate_to("http://example.test/").unwrap()
    fake.logs = ["INFO\tboot", "ERROR\tboom"]
    fake.aria_lines = ['- button "Go"', '- textbox "Search"']
    out_dir = tmp_path / "diag"
    bundle = browser.diagnostics_bundle(str(out_dir), " fail ").unwrap()
    assert bundle.directory() == str(out_dir)
    assert bundle.prefix() == "fail"
    assert bundle.url() == "http://example.test/"
    assert bundle.title() == "Example Domain"
    assert bundle.errors() == []
    assert len(bundle.files()) == 7
    assert "prefix=fail" in bundle.summary()
    state = Path(bundle.state_path()).read_text(encoding="utf-8")
    assert "url: http://example.test/" in state
    assert "title: Example Domain" in state
    assert "alert:" in state
    html = Path(bundle.html_path()).read_text(encoding="utf-8")
    assert "hello" in html
    aria = Path(bundle.aria_path()).read_text(encoding="utf-8")
    assert 'button "Go"' in aria
    console = Path(bundle.console_path()).read_text(encoding="utf-8")
    assert "ERROR\tboom" in console
    perf = Path(bundle.performance_path()).read_text(encoding="utf-8")
    assert "INFO\tboot" in perf
    actions = Path(bundle.actions_path()).read_text(encoding="utf-8")
    assert "goto http://example.test/" in actions
    assert bundle.screenshot_path() in fake.screenshot_files
    for path in [
        bundle.html_path(),
        bundle.state_path(),
        bundle.aria_path(),
        bundle.console_path(),
        bundle.performance_path(),
        bundle.actions_path(),
    ]:
        assert path in fake.private_files
    assert _error(browser.diagnostics_bundle("   ", "x")).startswith("invalid: ")


def test_actionability_diagnosis_and_ready_actions(namespace, fake) -> None:
    browser = _open(namespace)
    element = browser.wait_for_css("#go").unwrap()
    state = element.actionability().unwrap()
    assert state.is_visible() is True
    assert state.is_enabled() is True
    assert state.is_clickable() is True
    assert state.why_not_clickable() == "clickable"
    assert element.why_not_clickable().unwrap() == "clickable"
    fake.actionability[element.slot] = {"covered": True, "covering": "div#overlay"}
    covered = element.actionability().unwrap()
    assert covered.is_covered() is True
    assert covered.covering() == "div#overlay"
    assert covered.is_clickable() is False
    assert "covered by another element" in covered.why_not_clickable()
    assert "div#overlay" in element.why_not_clickable().unwrap()
    fake.actionability[element.slot] = {
        "visible": False,
        "enabled": False,
        "in_viewport": False,
    }
    hidden = element.actionability().unwrap()
    reason = hidden.why_not_clickable()
    assert "not visible" in reason
    assert "outside the viewport" in reason
    assert "disabled" in reason
    fake.actionability.pop(element.slot)
    element.click_when_ready(1).unwrap()
    assert fake.clicked[-1] == element.slot
    element.type_when_ready("hello", 1).unwrap()
    assert fake.typed[-1] == "hello"
    fake.queue_fault("actionability", "detached")
    assert _error(element.why_not_clickable()).startswith("detached: ")
    assert _error(element.click_when_ready(0)).startswith("invalid: ")
    assert _error(element.type_when_ready("x", 0)).startswith("invalid: ")


def test_element_scoped_text_matches(namespace, fake) -> None:
    browser = _open(namespace)
    element = browser.wait_for_css("#search").unwrap()
    fake.children[f"{element.slot}:#search"] = ["Alpha", "Beta 42"]
    by_pattern = namespace["by_text_matches"]
    found = element.find(by_pattern("Beta\\s+\\d+")).unwrap()
    assert found.get_text().unwrap() == "Beta 42"
    assert found.strategy_name() == "text_matches"
    every = element.find_all(by_pattern("a")).unwrap()
    assert [item.get_text().unwrap() for item in every] == ["Alpha", "Beta 42"]
    assert _error(element.find(by_pattern("["))).startswith("invalid: ")
    fake.queue_fault("find_by_text_matches_in", "timeout")
    assert _error(element.find(by_pattern("Beta"))).startswith("timeout: ")
    fake.queue_fault("find_all_by_text_matches_in", "timeout")
    assert _error(element.find_all(by_pattern("Beta"))).startswith("timeout: ")


def test_session_version_inspect_and_validation(namespace, fake, tmp_path) -> None:
    browser = _open(namespace)
    browser.navigate_to("http://example.test/").unwrap()
    snapshot = {
        "version": 1,
        "origin": "http://example.test",
        "cookies": [
            {
                "name": "sid",
                "value": "v",
                "domain": "example.test",
                "path": "/",
                "secure": False,
                "httpOnly": False,
                "expiry": 0,
                "sameSite": "Lax",
            }
        ],
        "localStorage": {"a": "1", "b": "2"},
        "sessionStorage": {"s": "3"},
    }
    single = tmp_path / "single.json"
    single.write_text(json.dumps(snapshot), encoding="utf-8")
    info = namespace["inspect_session"](str(single)).unwrap()
    assert info.version() == 1
    assert info.format() == "single"
    assert info.origins() == ["http://example.test"]
    assert info.cookie_count() == 1
    assert info.local_storage_count() == 2
    assert info.session_storage_count() == 1
    assert info.page_count() == 1
    assert "version=1" in info.summary()
    assert browser.session_info(str(single)).unwrap().version() == 1
    legacy = tmp_path / "legacy.json"
    legacy.write_text('{"origin":"http://example.test","cookies":[]}', encoding="utf-8")
    assert namespace["inspect_session"](str(legacy)).unwrap().version() == 0
    future = tmp_path / "future.json"
    future.write_text('{"version":2,"cookies":[]}', encoding="utf-8")
    assert "unsupported session version 2" in _error(browser.load_session(str(future)))
    assert _error(namespace["inspect_session"](str(future))).startswith("invalid: ")
    multi = tmp_path / "multi.json"
    multi.write_text(
        json.dumps(
            {
                "format": "polyglot-session-multi",
                "version": 1,
                "pages": [
                    {"url": "http://a.test/", "snapshot": json.dumps(snapshot)},
                    {
                        "url": "http://b.test/",
                        "snapshot": json.dumps(
                            {
                                "version": 1,
                                "origin": "http://b.test",
                                "cookies": [],
                                "localStorage": {},
                                "sessionStorage": {},
                            }
                        ),
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    multi_info = namespace["inspect_session"](str(multi)).unwrap()
    assert multi_info.version() == 1
    assert multi_info.format() == "polyglot-session-multi"
    assert multi_info.page_count() == 2
    assert multi_info.origins() == ["http://example.test", "http://b.test"]
    assert multi_info.cookie_count() == 1
    assert _error(browser.load_session(str(multi))).startswith("invalid: ")
    browser.save_session(str(tmp_path / "saved.json")).unwrap()
    assert "version:1" in fake.ran_scripts[-1][0]


def test_download_result_and_new_download_detection(namespace, fake, tmp_path) -> None:
    browser = _open(namespace)
    file_path = tmp_path / "report.bin"
    file_path.write_bytes(b"abc")
    download = browser.wait_for_download_result(" " + str(file_path) + " ", 1).unwrap()
    assert download.path() == str(file_path)
    assert download.name() == "report.bin"
    assert download.size() == 3
    assert download.is_complete() is True
    assert _error(browser.wait_for_download_result("  ", 1)).startswith("invalid: ")
    assert _error(browser.wait_for_download_result(str(file_path), 0)).startswith(
        "invalid: "
    )
    new_dir = tmp_path / "downloads"
    new_dir.mkdir()
    new_file = new_dir / "new.txt"
    new_file.write_text("hellodata", encoding="utf-8")
    fake.dir_listings[str(new_dir)] = [[], ["new.txt"], ["new.txt"]]
    fresh = browser.wait_for_new_download(" " + str(new_dir) + " ", 1).unwrap()
    assert fresh.name() == "new.txt"
    assert fresh.path() == str(new_file)
    assert fresh.size() == 9
    assert fresh.is_complete() is True
    assert _error(browser.wait_for_new_download("  ", 1)).startswith("invalid: ")
    assert _error(browser.wait_for_new_download(str(new_dir), 0)).startswith(
        "invalid: "
    )


def test_keyboard_press_and_shortcut_helpers(namespace, fake) -> None:
    browser = _open(namespace)
    browser.press_key(" ENTER ").unwrap()
    assert fake.keys_down[-1] == "ENTER"
    assert fake.keys_up[-1] == "ENTER"
    browser.shortcut("CONTROL", "a").unwrap()
    assert fake.keys_down[-3:] == ["ENTER", "CONTROL", "a"]
    assert fake.keys_up[-3:] == ["ENTER", "a", "CONTROL"]
    assert _error(browser.press_key("  ")).startswith("invalid: ")
    assert _error(browser.shortcut("", "a")).startswith("invalid: ")
    assert _error(browser.shortcut("CONTROL", "")).startswith("invalid: ")


def test_browser_pool_reuses_resets_and_closes(namespace, fake) -> None:
    cfg = namespace["config"]("chrome").with_headless(True)
    pool = namespace["browser_pool"](cfg, 1).unwrap()
    assert pool.max_size() == 1
    assert pool.idle_count() == 0
    assert pool.created_count() == 0
    assert _error(namespace["browser_pool"](cfg, 0)).startswith("invalid: ")
    assert _error(
        namespace["browser_pool"](namespace["config"]("safari"), 1)
    ).startswith("unsupported: ")
    first = pool.checkout().unwrap()
    assert pool.created_count() == 1
    assert pool.checked_out_count() == 1
    fake.cookies["sid"] = "secret"
    fake.local_storage["k"] = "v"
    fake.session_storage["s"] = "w"
    pool.release(first).unwrap()
    assert pool.idle_count() == 1
    assert pool.checked_out_count() == 0
    assert fake.cookies == {}
    assert fake.local_storage == {}
    assert fake.session_storage == {}
    assert fake.visited[-1] == "about:blank"
    second = pool.checkout().unwrap()
    assert pool.created_count() == 1
    assert pool.idle_count() == 0
    assert pool.checked_out_count() == 1
    third = pool.checkout().unwrap()
    assert pool.created_count() == 2
    assert pool.checked_out_count() == 2
    pool.release(second).unwrap()
    assert pool.idle_count() == 1
    closed_before = fake.close_calls
    pool.release(third).unwrap()
    assert pool.idle_count() == 1
    assert fake.close_calls == closed_before + 1
    pool.close_all().unwrap()
    assert pool.idle_count() == 0
    assert pool.checked_out_count() == 0
    assert fake.close_calls == closed_before + 2


# ---------------------------------------------------------------------------
# Real browser round trip, when selenium and a browser are present
# ---------------------------------------------------------------------------


def test_real_browser_round_trip_when_available(tmp_path) -> None:
    try:
        import selenium  # noqa: F401
    except Exception:
        pytest.skip("selenium is not installed")
    page = tmp_path / "probe.html"
    page.write_text(
        "<html><head><title>Probe</title></head><body>"
        "<button id='go' onclick='window.clicked = true;'>Go</button>"
        "</body></html>",
        encoding="utf-8",
    )
    url = page.as_uri()
    kind = _real_kind()
    lines = _run_program(
        tmp_path,
        f'    match selenium::open_browser_with("{kind}".to_string(), true, 10) {{\n'
        "        Ok(br) => {\n"
        f'            let moved = br.navigate_to("{url}".to_string());\n'
        "            match moved {\n"
        "                Ok(_done) => {\n"
        '                    println!("title={}", br.get_title().unwrap());\n'
        '                    let button = br.wait_for_css("#go".to_string()).unwrap();\n'
        "                    button.click().unwrap();\n"
        "                    let clicked = br.execute_js(\n"
        '                        "return window.clicked;".to_string(),\n'
        "                        None,\n"
        "                    ).unwrap();\n"
        '                    println!("clicked={}", clicked);\n'
        "                    br.close_browser().unwrap();\n"
        "                }\n"
        '                Err(problem) => { println!("navigation:{}", selenium::error_kind(problem)); }\n'
        "            }\n"
        "        }\n"
        '        Err(problem) => { println!("unavailable:{}", selenium::error_kind(problem)); }\n'
        "    }",
    )
    if lines and lines[0].startswith("unavailable:"):
        pytest.skip(f"real browser unavailable: {lines[0]}")
    assert lines == ["title=Probe", "clicked=true"], lines


def test_real_browser_round_trip_second_browser_when_available(tmp_path) -> None:
    try:
        import selenium  # noqa: F401
    except Exception:
        pytest.skip("selenium is not installed")
    kind = _real_kind()
    lines = _run_program(
        tmp_path,
        f'    match selenium::open_browser_with("{kind}".to_string(), true, 10) {{\n'
        "        Ok(br) => {\n"
        '            let moved = br.navigate_to("about:blank".to_string());\n'
        "            match moved {\n"
        "                Ok(_done) => {\n"
        '                    println!("title={}", br.get_title().unwrap());\n'
        '                    println!("js={}", br.execute_js("return 2 + 3;".to_string(), None).unwrap());\n'
        "                    br.close_browser().unwrap();\n"
        "                }\n"
        '                Err(problem) => { println!("navigation:{}", selenium::error_kind(problem)); }\n'
        "            }\n"
        "        }\n"
        '        Err(problem) => { println!("unavailable:{}", selenium::error_kind(problem)); }\n'
        "    }",
    )
    if lines and lines[0].startswith("unavailable:"):
        pytest.skip(f"real {kind} unavailable: {lines[0]}")
    assert lines == ["title=", "js=5"], lines


def test_real_browser_round_trip_new_helpers_when_available(tmp_path) -> None:
    try:
        import selenium  # noqa: F401
    except Exception:
        pytest.skip("selenium is not installed")
    page = (
        b"<html><head><title>Smoke</title>"
        b"<link rel='icon' href='data:,'></head><body>"
        b"<div id='shadow-host'></div>"
        b"<button id='retry-target'>one</button>"
        b"<script>"
        b"var root = document.getElementById('shadow-host').attachShadow({mode:'open'});"
        b"root.innerHTML = '<button id=\"shadow-button\">Shadow</button>';"
        b"setTimeout(function(){"
        b"var b = document.createElement('button');"
        b"b.id = 'late'; b.textContent = 'Late';"
        b"document.body.appendChild(b);"
        b"}, 1200);"
        b"setTimeout(function(){"
        b"var b = document.createElement('button');"
        b"b.id = 'late-action'; b.textContent = 'Act';"
        b"b.onclick = function(){ window.late_action = true; };"
        b"document.body.appendChild(b);"
        b"}, 3200);"
        b"</script>"
        b"<img src='/missing' alt=''>"
        b"</body></html>"
    )

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            if self.path == "/":
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(page)))
                self.end_headers()
                self.wfile.write(page)
                return
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, format: str, *args) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    url = f"http://127.0.0.1:{server.server_address[1]}/"
    session = tmp_path / "session.json"
    kind = _real_kind()
    console_steps = ""
    if kind != "firefox":
        console_steps = (
            "                    br.clear_console_log().unwrap();\n"
            "                    let ignored = br.execute_js(\n"
            "                        \"console.error('smoke-console-error'); return 'ok';\".to_string(),\n"
            "                        None\n"
            "                    ).unwrap();\n"
            "                    let console = br.wait_for_console_error(5).unwrap();\n"
            '                    println!("console={}", console);\n'
            "                    br.wait_for_network_idle(5).unwrap();\n"
            "                    let failed = br.failed_requests().unwrap();\n"
            '                    println!("failed={}", failed[0]);\n'
        )
    try:
        lines = _run_program(
            tmp_path,
            f'    match selenium::open_browser_with("{kind}".to_string(), true, 20) {{\n'
            "        Ok(br) => {\n"
            f"            match br.navigate_to({json.dumps(url)}.to_string()) {{\n"
            "                Ok(_done) => {\n"
            "                    let shadow = br.find(\n"
            '                        selenium::by_shadow("#shadow-host >>> #shadow-button".to_string())'
            "                    ).unwrap();\n"
            '                    println!("shadow={}", shadow.get_text().unwrap());\n'
            '                    let old = br.wait_for_css("#retry-target".to_string()).unwrap();\n'
            "                    let ignored = br.execute_js(\n"
            "                        \"var e=document.getElementById('retry-target');e.parentNode.removeChild(e);var b=document.createElement('button');b.id='retry-target';b.textContent='Retry';document.body.appendChild(b);return 'ok';\".to_string(),\n"
            "                        None\n"
            "                    ).unwrap();\n"
            "                    let fresh = br.refind(old).unwrap();\n"
            '                    println!("refind={}", fresh.get_text().unwrap());\n'
            "                    let late = br.find_retry(\n"
            '                        selenium::by_css("#late".to_string()), 30, 8\n'
            "                    ).unwrap();\n"
            '                    println!("retry={}", late.get_text().unwrap());\n'
            "                    br.retry_action(\n"
            '                        selenium::by_css("#late-action".to_string()), 30, 8,\n'
            "                        |node| node.click()\n"
            "                    ).unwrap();\n"
            "                    let acted = br.execute_js(\n"
            '                        "return String(window.late_action === true);".to_string(),\n'
            "                        None\n"
            "                    ).unwrap();\n"
            '                    println!("action={}", acted);\n'
            '                    br.add_cookie("sid".to_string(), "abc".to_string()).unwrap();\n'
            "                    let ignored = br.execute_js(\n"
            "                        \"localStorage.setItem('smoke-local','yes');sessionStorage.setItem('smoke-session','yes');return 'ok';\".to_string(),\n"
            "                        None\n"
            "                    ).unwrap();\n"
            f"                    br.save_session({json.dumps(str(session))}.to_string()).unwrap();\n"
            "                    br.delete_all_cookies().unwrap();\n"
            "                    let ignored = br.execute_js(\n"
            "                        \"localStorage.removeItem('smoke-local');sessionStorage.removeItem('smoke-session');return 'ok';\".to_string(),\n"
            "                        None\n"
            "                    ).unwrap();\n"
            f"                    br.load_session({json.dumps(str(session))}.to_string()).unwrap();\n"
            "                    let cookie = br.execute_js(\n"
            '                        "return document.cookie;".to_string(),\n'
            "                        None\n"
            "                    ).unwrap();\n"
            "                    let local = br.execute_js(\n"
            "                        \"return localStorage.getItem('smoke-local');\".to_string(),\n"
            "                        None\n"
            "                    ).unwrap();\n"
            "                    let stored = br.execute_js(\n"
            "                        \"return sessionStorage.getItem('smoke-session');\".to_string(),\n"
            "                        None\n"
            "                    ).unwrap();\n"
            '                    println!("session={};{};{}", cookie, local, stored);\n'
            + console_steps
            + "                    br.close_browser().unwrap();\n"
            "                }\n"
            '                Err(problem) => { println!("navigation:{}", selenium::error_kind(problem)); }\n'
            "            }\n"
            "        }\n"
            '        Err(problem) => { println!("unavailable:{}", selenium::error_kind(problem)); }\n'
            "    }",
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
    if lines and lines[0].startswith("unavailable:"):
        pytest.skip(f"real browser unavailable: {lines[0]}")
    assert lines[:5] == [
        "shadow=Shadow",
        "refind=Retry",
        "retry=Late",
        "action=true",
        "session=sid=abc;yes;yes",
    ], lines
    if kind == "firefox":
        assert len(lines) == 5, lines
    else:
        assert len(lines) == 7, lines
        assert lines[5].startswith("console="), lines
        assert "smoke-console-error" in lines[5], lines
        assert lines[6].startswith("failed=404 "), lines
        assert lines[6].endswith("/missing"), lines


def test_real_browser_round_trip_new_surfaces_when_available(tmp_path) -> None:
    try:
        import selenium  # noqa: F401
    except Exception:
        pytest.skip("selenium is not installed")
    kind = _real_kind()
    page = tmp_path / "surfaces.html"
    page.write_text(
        "<html><head><title>Surfaces</title></head><body>"
        "<div id='wrap'><button id='go'>Go</button><span>Beta 42</span></div>"
        "</body></html>",
        encoding="utf-8",
    )
    url = page.as_uri()
    diag = tmp_path / "diag"
    lines = _run_program(
        tmp_path,
        f'    match selenium::open_browser_with("{kind}".to_string(), true, 15) {{\n'
        "        Ok(br) => {\n"
        f"            match br.navigate_to({json.dumps(url)}.to_string()) {{\n"
        "                Ok(_done) => {\n"
        f'                    println!("level={{}}", selenium::support_level("{kind}".to_string(), "url_blocking".to_string()));\n'
        '                    let button = br.wait_for_css("#go".to_string()).unwrap();\n'
        "                    let state = button.actionability().unwrap();\n"
        '                    println!("clickable={}", state.is_clickable());\n'
        '                    println!("why={}", button.why_not_clickable().unwrap());\n'
        '                    let wrap = br.wait_for_css("#wrap".to_string()).unwrap();\n'
        '                    let scoped = wrap.find(selenium::by_text_matches("Beta\\\\s+\\\\d+".to_string())).unwrap();\n'
        '                    println!("scoped={}", scoped.get_text().unwrap());\n'
        f'                    let bundle = br.diagnostics_bundle({json.dumps(str(diag))}.to_string(), "smoke".to_string()).unwrap();\n'
        '                    println!("bundle={}", bundle.files().len());\n'
        "                    br.close_browser().unwrap();\n"
        "                }\n"
        '                Err(problem) => { println!("navigation:{}", selenium::error_kind(problem)); }\n'
        "            }\n"
        "        }\n"
        '        Err(problem) => { println!("unavailable:{}", selenium::error_kind(problem)); }\n'
        "    }",
    )
    if lines and lines[0].startswith("unavailable:"):
        pytest.skip(f"real {kind} unavailable: {lines[0]}")
    assert lines[0] == ("level=unsupported" if kind == "firefox" else "level=full")
    assert lines[1:] == [
        "clickable=true",
        "why=clickable",
        "scoped=Beta 42",
        "bundle=7",
    ], lines
    assert (diag / "smoke-state.txt").is_file()
