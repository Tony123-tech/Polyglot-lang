"""`sleep_ms` inside a native async fn maps to the reactor's own timer.

The native lane already carried `polyglot_sleep_ms`; what was missing was the
name mapping, so a native build of an async function that slept called an
undefined function. The rest of the driver surface (`block_on`, `spawn`,
`select!`) still needs an internal plain future and is not claimed here.
"""

from __future__ import annotations

import asyncio

import pytest

SOURCES = {
    "test_native_nap": """
async fn test_native_nap() -> i64 {
    sleep_ms(10).await;
    5
}
""",
}


@pytest.mark.native
def test_a_native_async_fn_awaits_its_timer(native_ns):
    value = asyncio.run(native_ns["test_native_nap"]())

    assert value == 5
