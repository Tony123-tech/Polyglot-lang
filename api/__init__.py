"""ASPI — Polyglot HTTP layer (compile-as-a-service)."""

from api.config import get_config

# `app` is a PEP 562 lazy attribute: it exists only once __getattr__
# imports the server, so the __all__ audit reads it as undefined.
__all__ = ["app", "get_config"]  # pylint: disable=undefined-all-variable


def __getattr__(name: str):
    if name == "app":
        from api.server import app

        return app
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
