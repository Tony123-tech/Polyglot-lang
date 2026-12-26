# std:selenium

std:selenium — drive a real browser from Polyglot (reference lane).

The module starts a browser, moves it to a url, and drives the page: lookups
by CSS or any other `By` strategy, clicks, typing, scripts, waits, cookies,
storage, window geometry, alerts, frames, windows, select elements, file
upload and action chains. Anything that can be decided without a browser —
which defaults apply, whether a url is one this transport will accept, how a
timeout is spelled — is decided here, so the seam underneath stays a thin
translation of the browser verbs and a fake can stand in for it in a test.

The full seam is listed in `docs/stdlib.md`; the core verbs are shown below.
Every call is
`Result`-shaped:

__selenium_open(kind, headless, width, height, timeout_ms, proxy)
-> Result<i64, String>            a browser slot
__selenium_goto(slot, url)          -> Result<(), String>
__selenium_wait_css(slot, selector, timeout_ms)
-> Result<i64, String>            an element slot
__selenium_query_all_css(slot, selector, timeout_ms)
-> Result<Vec<i64>, String>       every match, as a snapshot
__selenium_query_all_css_in(element, selector, timeout_ms)
-> Result<Vec<i64>, String>       every match inside one element
__selenium_get_attr(element, name)  -> Result<String, String>
__selenium_execute_js(slot, script, args) -> Result<String, String>
__selenium_get_title(slot)          -> Result<String, String>
__selenium_scroll_to(slot, x, y)    -> Result<(), String>
__selenium_scroll_into_view(element) -> Result<(), String>
__selenium_clear(element)           -> Result<(), String>
__selenium_wait_ready(slot, timeout_ms) -> Result<(), String>
__selenium_click(element)             -> Result<(), String>
__selenium_send_keys(element, text)   -> Result<(), String>
__selenium_text(element)              -> Result<String, String>
__selenium_html(slot)               -> Result<String, String>
__selenium_screenshot(slot)         -> Result<Vec<u8>, String>
__selenium_quit(slot)               -> Result<(), String>

A seam failure is a `kind: detail` string, and `error_kind` splits the kind
back out so a caller can branch on it without matching prose:

unsupported  this module will not drive that browser
invalid      a bad argument, caught here before the seam is asked
not-installed the `selenium` package or its driver is missing
launch       the browser did not start
navigation   the url did not load
timeout      the selector never appeared
element      the element existed but the action failed on it
detached     a slot is closed or unknown (a double `close_browser` is not
this: closing twice is allowed and returns Ok)

What this version deliberately does not do, each stated so nothing here is
read as more than it is:

* a batch lookup is a snapshot: `query_all_css` and `find_all` wait for the
first match and return what existed at that moment, so a page that
appends rows while it runs yields the rows present at the first one;
* `execute_js` returns text, not a value of its own type: a script result is
a value of unknown type and the language has no `Any`, so a string comes
back as-is, `null` as "", and anything else as JSON for `std:json_text`;
* chrome, firefox and edge only; safari is not in the list (`sel-4`);
* frames are switched by index, and window handles are opaque strings —
both are handles, not live objects the language can inspect;
* a `Frame` is a view of the browser's current frame, not a saved context:
a later `switch_to_*` call changes what an existing `Frame` sees;
* a cookie value that contains a tab or a newline cannot come back intact:
the seam sends one cookie per line with tab-separated fields;
* the reference lane only — the seam lives in `backends/python/translator.py`
and nowhere else, and `selenium` is an optional host package, so a program
that includes this module still compiles on a machine with no browser.

Close the browser yourself: it is a process, and leaving it to the end of the
program is how stray processes happen. `close_browser` is idempotent, so an
error path may close again defensively. (`defer` is lexed but not lowered by
the reference backend today, which is why this module cannot offer it.)

## Public API

- `error_kind` (fn)
- `ErrorInfo` (struct)
- `error_detail` (fn)
- `error_info` (fn)
- `is_retryable_error` (fn)
- `SupportEntry` (struct)
- `support_level` (fn)
- `support_matrix` (fn)
- `Deadline` (struct)
- `deadline` (fn)
- `deadline_from_ms` (fn)
- `RetryPolicy` (struct)
- `retry_policy` (fn)
- `RetryReport` (struct)
- `Actionability` (struct)
- `Download` (struct)
- `SessionInfo` (struct)
- `DiagnosticsBundle` (struct)
- `BrowserPool` (struct)
- `By` (struct)
- `Keys` (struct)
- `BrowserConfig` (struct)
- `Browser` (struct)
- `Element` (struct)
- `WindowSize` (struct)
- `WindowPosition` (struct)
- `ElementRect` (struct)
- `Found` (struct)
- `Alert` (struct)
- `Frame` (struct)
- `WindowHandle` (struct)
- `Select` (struct)
- `Cookie` (struct)
- `redact_cookie` (fn)
- `inspect_session` (fn)
- `by_css` (fn)
- `by_shadow` (fn)
- `by_text` (fn)
- `by_text_matches` (fn)
- `by_role` (fn)
- `by_role_name` (fn)
- `by_label` (fn)
- `open_browser` (fn)
- `config` (fn)
- `open_with_config` (fn)
- `action_chain` (fn)
- `browser_pool` (fn)
- `new_action_chain` (fn)
- `open_browser_with` (fn)
- `ActionChain` (struct)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
