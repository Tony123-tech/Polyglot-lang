"""Tier 3, second slice: a frame that can actually suspend.

Before this tranche the async story on the Python lane was a shape, not a
mechanism:

* `.await` did not parse. `await` is a keyword token, and the postfix `.`
  branch only accepted an `IDENT`, so `work().await` was
  `expected field or method name after '.'`. The prefix form `await expr`
  worked, which is not how the overwhelmingly common code spells it.
* `Await` lowered to an unconditional `Await requires async context` refusal,
  even inside an `async fn`. Since `async fn` already became an
  `AsyncFunctionDef`, that left a body full of `await` that could never be
  written.
* Nothing drove a coroutine. `async fn` called from `main` returned a coroutine
  object and `main` had no way to run it.

What this slice adds: `expr.await` parsing, an async depth so `await` is legal
exactly inside `async fn`, `block_on(future)` to drive one frame from sync code,
`join!(a, b)` to interleave two, and `yield_now().await` as a suspension point
that makes the interleaving observable.
"""

from __future__ import annotations

import inspect

import pytest

from backends import get_backend
from backends.python.translator import TranslateError
from compiler.core.lexer import lex
from compiler.core.parser import parse


def _namespace(source: str):
    return get_backend("python", trusted=True).compile(parse(lex(source)))


def _run(source: str) -> None:
    _namespace(source)["main"]()


NESTED_AWAIT = """
async fn work() -> i64 { 7 }

async fn caller() -> i64 {
    let a = work().await;
    let b = work().await;
    a + b
}

fn main() {
    print(block_on(caller()));
}
"""

INTERLEAVE = """
async fn ping() -> i64 {
    print("ping-start");
    yield_now().await;
    print("ping-end");
    1
}

async fn pong() -> i64 {
    print("pong-start");
    yield_now().await;
    print("pong-end");
    2
}

fn main() {
    let r = join!(ping(), pong());
    print(r[0] + r[1]);
}
"""

AWAIT_OUTSIDE_ASYNC = """
async fn work() -> i64 { 1 }

fn main() {
    let x = work().await;
    print(x);
}
"""


def test_postfix_await_drives_a_frame(capsys):
    _run(NESTED_AWAIT)

    assert capsys.readouterr().out.splitlines() == ["14"]


def test_a_called_async_fn_is_a_coroutine_not_a_value():
    """Calling an `async fn` suspends nothing: it hands back a future."""
    namespace = _namespace("async fn work() -> i64 { 1 }")

    future = namespace["work"]()

    assert inspect.iscoroutine(future)
    future.close()


def test_join_interleaves_two_frames(capsys):
    """The frames take turns, so the two starts come before the two ends."""
    _run(INTERLEAVE)

    assert capsys.readouterr().out.splitlines() == [
        "ping-start",
        "pong-start",
        "ping-end",
        "pong-end",
        "3",
    ]


def test_await_outside_an_async_fn_is_refused():
    with pytest.raises(TranslateError) as caught:
        _namespace(AWAIT_OUTSIDE_ASYNC)

    message = str(caught.value)

    assert "`await` outside an `async fn`" in message
    assert "block_on" in message


def test_prefix_await_still_works_inside_async_fn(capsys):
    """The old message fired on every await, so this is the regression guard."""
    _run(
        """
async fn work() -> i64 { 5 }

async fn caller() -> i64 {
    let x = await work();
    x
}

fn main() {
    print(block_on(caller()));
}
"""
    )

    assert capsys.readouterr().out.splitlines() == ["5"]
