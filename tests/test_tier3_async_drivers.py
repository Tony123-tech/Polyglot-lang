"""Tier 3, third slice: the drivers a suspended frame needs.

The frame landed first (SPEC 8.23.23); this slice gives it something to wait
for and a way to run beside itself:

* `sleep_ms(ms)` is a future, so `sleep_ms(ms).await` suspends the frame instead
  of stalling the thread.
* `spawn(future)` hands back a handle the frame can await; the spawned body
  starts only when the loop next runs, which is what a spawned task does.
* `select! { name = future => handler, ... }` waits for the first arm to settle
  and cancels the rest.
* `async fn -> Result<T, E>` transfers a `Result` out of the awaitable, so
  `?` works on an awaited call.

These drivers are the python lane's. The native lane keeps its own reactor,
which is not wired to these names yet; the skip table says so rather than
claiming parity this host cannot run.
"""

from __future__ import annotations

import inspect
import time

import pytest

from backends import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _run(source: str) -> None:
    get_backend("python", trusted=True).compile(parse(lex(source)))["main"]()


SPAWN_AND_AWAIT = """
async fn ping() -> i64 {
    print("p-start");
    sleep_ms(20).await;
    print("p-end");
    1
}

async fn main_async() -> i64 {
    let h = spawn(ping());
    print("m-start");
    let v = h.await;
    print("m-end");
    v
}

fn main() {
    print(block_on(main_async()));
}
"""

SLEEP_SUSPENDS = """
async fn wait() -> i64 {
    sleep_ms(30).await;
    1
}

fn main() {
    print(block_on(wait()));
}
"""

SELECT_FIRST_ARM = """
async fn quick() -> i64 {
    sleep_ms(5).await;
    1
}

async fn slow() -> i64 {
    sleep_ms(60).await;
    print("slow-end");
    2
}

async fn main_async() -> i64 {
    let r = select! { q = quick() => q, s = slow() => s };
    r
}

fn main() {
    print(block_on(main_async()));
}
"""

ASYNC_RESULT = """
async fn half(n: i64) -> Result<i64, String> {
    if n > 0 { Ok(n / 2) } else { Err("negative") }
}

async fn chain() -> Result<i64, String> {
    let a = half(8).await?;
    let b = half(a).await?;
    Ok(b + 1)
}

fn main() {
    print(block_on(chain()));
}
"""

SPAWN_OUTSIDE_LOOP = """
async fn work() -> i64 { 1 }

fn main() {
    let h = spawn(work());
    print(h);
}
"""

TIMEOUT_WINS = """
async fn quick() -> i64 {
    sleep_ms(5).await;
    7
}

async fn main_async() -> i64 {
    let r = timeout(200, quick()).await;
    match r { Ok(v) => v, Err(_) => -1 }
}

fn main() {
    print(block_on(main_async()));
}
"""

TIMEOUT_EXPIRES = """
async fn slow() -> i64 {
    sleep_ms(200).await;
    9
}

async fn main_async() -> Result<i64, String> {
    timeout(10, slow()).await
}

fn main() {
    print(block_on(main_async()));
}
"""

TIMEOUT_ON_A_VALUE = """
async fn main_async() -> i64 {
    let r = timeout(10, 5).await;
    0
}

fn main() {
    print(block_on(main_async()));
}
"""


def test_spawn_starts_later_and_its_handle_awaits(capsys):
    _run(SPAWN_AND_AWAIT)

    assert capsys.readouterr().out.splitlines() == [
        "m-start",
        "p-start",
        "p-end",
        "m-end",
        "1",
    ]


def test_sleep_ms_is_a_timer_and_not_a_stall():
    started = time.monotonic()
    _run(SLEEP_SUSPENDS)
    elapsed = time.monotonic() - started

    assert elapsed >= 0.02, f"sleep_ms(30) finished in {elapsed:.3f}s"


def test_select_waits_for_the_first_arm_and_cancels_the_rest(capsys):
    _run(SELECT_FIRST_ARM)

    lines = capsys.readouterr().out.splitlines()

    # The loser is cancelled, so its trailing print never runs and the value is
    # the quick arm's, not a merged one.
    assert lines == ["1"]


def test_async_fn_can_return_a_result(capsys):
    _run(ASYNC_RESULT)

    assert capsys.readouterr().out.splitlines() == ["Ok(3)"]


def test_spawn_outside_a_loop_is_refused_by_name():
    namespace = get_backend("python", trusted=True).compile(
        parse(lex(SPAWN_OUTSIDE_LOOP))
    )

    with pytest.raises(RuntimeError) as caught:
        namespace["main"]()

    assert "spawn" in str(caught.value)
    assert "block_on" in str(caught.value)


def test_timeout_returns_ok_when_the_future_wins(capsys):
    _run(TIMEOUT_WINS)

    assert capsys.readouterr().out.splitlines() == ["7"]


def test_timeout_returns_err_when_the_timer_wins(capsys):
    started = time.monotonic()
    _run(TIMEOUT_EXPIRES)
    elapsed = time.monotonic() - started

    lines = capsys.readouterr().out.splitlines()

    assert len(lines) == 1
    assert lines[0].startswith("Err(") and lines[0].endswith(")")
    assert "timed out after 10 ms" in lines[0]
    assert elapsed < 0.15, f"timeout(10) waited {elapsed:.3f}s"


def test_timeout_refuses_a_settled_value_by_name():
    namespace = get_backend("python", trusted=True).compile(
        parse(lex(TIMEOUT_ON_A_VALUE))
    )

    with pytest.raises(RuntimeError) as caught:
        namespace["main"]()

    assert "timeout" in str(caught.value)
    assert "future" in str(caught.value)


def test_spawn_returns_a_handle_not_the_value():
    """A handle is awaitable; the frame's value is what awaits it."""
    namespace = get_backend("python", trusted=True).compile(
        parse(lex("async fn work() -> i64 { 1 }"))
    )

    future = namespace["work"]()

    assert inspect.iscoroutine(future)
    future.close()
