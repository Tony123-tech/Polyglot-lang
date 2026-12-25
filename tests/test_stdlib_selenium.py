"""Tests for ``std:selenium``, a browser driven through nine host calls.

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

import os
import subprocess
import sys
from pathlib import Path

import pytest

from backends.python.translator import _Option, compile_rust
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
    assert opens == [("open", "edge", False, 1600, 900, 15000, "127.0.0.1:7890")]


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
    assert opens == [("open", "firefox", False, 1280, 720, 15000, "")]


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
    assert lines in (["not-installed"], ["launch"]), lines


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
    assert browser.supports("cookies") is True
    assert browser.supports("not-a-feature") is False
    fake.capabilities = "cookies,windows"
    assert browser.supports("windows") is True
    assert browser.supports("alerts") is False


def test_cookies_round_trip(namespace, fake) -> None:
    browser = _open(namespace)
    browser.add_cookie("session", "abc").unwrap()
    assert browser.cookies().unwrap() == "session=abc"
    browser.delete_cookie("session").unwrap()
    assert browser.cookies().unwrap() == ""
    browser.add_cookie("a", "1").unwrap()
    browser.add_cookie("b", "2").unwrap()
    browser.delete_all_cookies().unwrap()
    assert browser.cookies().unwrap() == ""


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
