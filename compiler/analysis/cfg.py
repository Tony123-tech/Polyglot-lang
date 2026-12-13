"""Configuration predicates for `#[cfg(...)]` and `cfg!(...)`.

The toolchain has no manifest or feature resolver. Configuration values come
from the command line (`--cfg key=value`, repeatable) and nothing else, so a
build is reproducible from the invocation alone. A key that was not configured
is false; that is the same default Rust gives an unknown `cfg`.
"""

from __future__ import annotations

_CONFIG: dict[str, str] = {}


class CfgError(Exception):
    def __init__(self, message: str, line: int = 1, col: int = 1) -> None:
        super().__init__(message)
        self.message = message
        self.line = line
        self.col = col


def configure(values: dict[str, str]) -> None:
    _CONFIG.clear()
    _CONFIG.update(values)


def current() -> dict[str, str]:
    return dict(_CONFIG)


def parse_assignment(text: str) -> tuple[str, str]:
    """Split ``key=value`` / ``key="value"`` exactly once."""
    if "=" not in text:
        raise CfgError(f"expected key=value, got {text!r}")
    key, value = text.split("=", 1)
    key = key.strip()
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        value = value[1:-1]
    if not key:
        raise CfgError(f"expected a key before '=' in {text!r}")
    return key, value


def _strip(text: str) -> str:
    text = text.strip()
    if text.startswith("(") and text.endswith(")"):
        return text[1:-1].strip()
    return text


def predicate(text: str) -> bool:
    """Evaluate the inside of `cfg!(...)` or `#[cfg(...)]`."""
    text = _strip(text)
    if text.startswith("not"):
        return not predicate(_strip(text[3:]))
    if text.startswith("all"):
        return all(predicate(part) for part in _split(text[3:]))
    if text.startswith("any"):
        return any(predicate(part) for part in _split(text[3:]))
    key, _, value = text.partition("=")
    key = key.strip()
    if not key:
        raise CfgError(f"empty predicate in {text!r}")
    if not value:
        return key in _CONFIG
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] == '"':
        value = value[1:-1]
    return _CONFIG.get(key) == value


def _split(text: str) -> list[str]:
    body = _strip(text)
    if not body:
        return []
    parts: list[str] = []
    depth = 0
    start = 0
    for index, char in enumerate(body):
        if char == "(":
            depth += 1
        elif char == ")":
            depth -= 1
        elif char == "," and depth == 0:
            parts.append(body[start:index].strip())
            start = index + 1
    tail = body[start:].strip()
    if tail:
        parts.append(tail)
    return parts


def filter_items(program):
    """Drop items whose `#[cfg(...)]` is false, recursively into inline modules."""
    kept = []
    dropped: set[str] = set()
    for item in program.items:
        attributes = getattr(item, "attributes", None) or []
        enabled = True
        for attribute in attributes:
            if getattr(attribute, "name", None) != "cfg":
                continue
            try:
                enabled = predicate(attribute.args or "")
            except CfgError:
                enabled = False
            if not enabled:
                break
        if not enabled:
            _record_dropped(item, dropped)
            continue
        inner = getattr(item, "items", None)
        if isinstance(inner, list):
            item.items = [child for child in inner if _enabled(child)]
            for child in inner:
                if child not in item.items:
                    _record_dropped(child, dropped)
        kept.append(item)
    program.items = kept
    # A name the configuration removed is still a name the source spells; the
    # call that reaches it sits in a branch `cfg!` folded away. Recording it
    # keeps that program compilable, which is what 10.202 promises: the
    # invocation decides which items exist, not which references are legal.
    program.cfg_dropped = frozenset(dropped)
    return program


def _record_dropped(item: object, into: set[str]) -> None:
    """Add the name of a dropped item, and of any dropped inline children."""
    name = getattr(item, "name", None)
    if isinstance(name, str):
        into.add(name)
    children = getattr(item, "items", None)
    if isinstance(children, list):
        for child in children:
            if not _enabled(child):
                _record_dropped(child, into)


def _enabled(item) -> bool:
    attributes = getattr(item, "attributes", None) or []
    for attribute in attributes:
        if getattr(attribute, "name", None) != "cfg":
            continue
        try:
            if not predicate(attribute.args or ""):
                return False
        except CfgError:
            return False
    return True
