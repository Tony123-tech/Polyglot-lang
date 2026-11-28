"""Shims for the oldest interpreter the source is expected to run on.

The floor is Python 3.10 (SPEC 9.9). Two standard-library conveniences it lacks
are worth a single import site rather than a version check in every module that
needs one:

* ``tomllib`` arrived in 3.11; on 3.10 the third-party ``tomli`` is the same
  parser under a different name, so ``toml`` here refers to whichever module
  the host provides and call sites keep using ``loads``/``load``/
  ``TOMLDecodeError`` unchanged.
* ``typing.Self`` arrived in 3.11. It is a annotation-only alias, and every
  module in this project imports ``from __future__ import annotations``, so on
  3.10 a bare ``TypeVar`` stands in for it and the annotation is never
  evaluated.
"""

from __future__ import annotations

try:  # Python 3.11+
    from typing import Self
except ImportError:  # Python 3.10
    from typing import TypeVar

    Self = TypeVar("Self")

try:  # Python 3.11+
    import tomllib as toml
except ModuleNotFoundError:  # Python 3.10
    import tomli as toml

__all__ = ["Self", "toml"]
