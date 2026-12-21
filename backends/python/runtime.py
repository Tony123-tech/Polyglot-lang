"""Runtime helpers used by the Python backend."""

from __future__ import annotations

import struct
from typing import ClassVar


def panic(msg: str = "") -> None:
    raise RuntimeError(msg or "panic")


def assert_eq(a, b) -> None:
    if a != b:
        raise AssertionError(f"{a!r} != {b!r}")


def assert_ne(a, b) -> None:
    if a == b:
        raise AssertionError(f"{a!r} == {b!r}")


# ---------------------------------------------------------------------------
# N7: usize / isize boundary helpers
# ---------------------------------------------------------------------------

import sys

# Target pointer width (default: host). Can be overridden per compile via
# set_target_width(); SPEC 2.4.10-2.4.12.
HOST_TARGET_WIDTH = 64 if sys.maxsize > 2**32 else 32
_TARGET_WIDTH = HOST_TARGET_WIDTH


def set_target_width(width: int) -> None:
    """Set the simulated target width (32 or 64). SPEC 2.4.12(c)."""
    global _TARGET_WIDTH
    if width not in (32, 64):
        raise ValueError(f"target width must be 32 or 64, got {width}")
    _TARGET_WIDTH = width


def get_target_width() -> int:
    """Return the current target width."""
    return _TARGET_WIDTH


def _validated_width(width: int | None) -> int:
    target_width = _TARGET_WIDTH if width is None else width
    if target_width not in (32, 64):
        raise ValueError(f"target width must be 32 or 64, got {target_width}")
    return target_width


def _usize_max(width: int | None = None) -> int:
    return 2 ** _validated_width(width) - 1


def _isize_min(width: int | None = None) -> int:
    return -(2 ** (_validated_width(width) - 1))


def _isize_max(width: int | None = None) -> int:
    return 2 ** (_validated_width(width) - 1) - 1


def cast_usize(value: int, *, target_width: int | None = None) -> int:
    """`expr as usize`: range check, raise OverflowError if out of range.

    SPEC 2.4.6: no implicit conversion.
    SPEC 2.4.9: OverflowError only at an explicit `as` boundary.
    """
    if not isinstance(value, int):
        raise TypeError(f"cannot cast {type(value).__name__} to usize")
    width = _validated_width(target_width)
    if value < 0 or value > _usize_max(width):
        raise OverflowError(
            f"value {value} does not fit in usize (target width {width}-bit)"
        )
    return value


def cast_isize(value: int, *, target_width: int | None = None) -> int:
    """`expr as isize`: range check, raise OverflowError if out of range."""
    if not isinstance(value, int):
        raise TypeError(f"cannot cast {type(value).__name__} to isize")
    width = _validated_width(target_width)
    if value < _isize_min(width) or value > _isize_max(width):
        raise OverflowError(
            f"value {value} does not fit in isize (target width {width}-bit)"
        )
    return value


def cast_i64(value, *, literal_out_of_range: bool = False) -> int:
    """`expr as i64`: wrap to signed 64-bit range (matches Rust semantics)."""
    return cast_int(value, "i64", literal_out_of_range=literal_out_of_range)


# ---------------------------------------------------------------------------
# M4: additional integer casts
# ---------------------------------------------------------------------------

_INT_SPECS = {
    "i8": (8, True),
    "i16": (16, True),
    "i32": (32, True),
    "i64": (64, True),
    "i128": (128, True),
    "u8": (8, False),
    "u16": (16, False),
    "u32": (32, False),
    "u64": (64, False),
    "u128": (128, False),
}


def _int_range(name: str, target_width: int | None = None):
    if name == "isize":
        w = _validated_width(target_width)
        return -(1 << (w - 1)), (1 << (w - 1)) - 1
    if name == "usize":
        w = _validated_width(target_width)
        return 0, (1 << w) - 1
    bits, signed = _INT_SPECS[name]
    if signed:
        return -(1 << (bits - 1)), (1 << (bits - 1)) - 1
    return 0, (1 << bits) - 1


def cast_int(
    value,
    ty: str,
    *,
    target_width: int | None = None,
    literal_out_of_range: bool = False,
) -> int:
    """Cast integer to target type.

    For Python backend (M4): if literal_out_of_range is True, raise
    OverflowError at the `as` boundary. Otherwise apply Rust-like wrapping
    for fixed-width integers and range checking for pointer-sized types.
    """
    if isinstance(value, bool):
        value = int(value)
    elif isinstance(value, str):
        if len(value) == 1:
            value = ord(value)
        else:
            raise TypeError(f"cannot cast str to {ty}")
    elif isinstance(value, float):
        import math

        if math.isnan(value) or math.isinf(value):
            value = 0
        else:
            value = int(value)
    if not isinstance(value, int):
        raise TypeError(f"cannot cast {type(value).__name__} to {ty}")
    if literal_out_of_range:
        lo, hi = _int_range(ty, target_width)
        raise OverflowError(f"value {value} does not fit in {ty} (range {lo}..={hi})")
    if ty == "usize":
        # explicit as usize: range check per existing behavior
        return cast_usize(value, target_width=target_width)
    if ty == "isize":
        return cast_isize(value, target_width=target_width)
    if ty not in _INT_SPECS:
        raise TypeError(f"unsupported integer cast target {ty}")
    bits, signed = _INT_SPECS[ty]
    mask = (1 << bits) - 1
    v = value & mask
    if signed:
        sign = 1 << (bits - 1)
        if v >= sign:
            v -= 1 << bits
    return v


def cast_i8(value: int, *, literal_out_of_range: bool = False) -> int:
    return cast_int(value, "i8", literal_out_of_range=literal_out_of_range)


def cast_i16(value: int, *, literal_out_of_range: bool = False) -> int:
    return cast_int(value, "i16", literal_out_of_range=literal_out_of_range)


def cast_i32(value: int, *, literal_out_of_range: bool = False) -> int:
    return cast_int(value, "i32", literal_out_of_range=literal_out_of_range)


def cast_i128(value: int, *, literal_out_of_range: bool = False) -> int:
    return cast_int(value, "i128", literal_out_of_range=literal_out_of_range)


def cast_u8(value: int, *, literal_out_of_range: bool = False) -> int:
    return cast_int(value, "u8", literal_out_of_range=literal_out_of_range)


def cast_u16(value: int, *, literal_out_of_range: bool = False) -> int:
    return cast_int(value, "u16", literal_out_of_range=literal_out_of_range)


def cast_u32(value: int, *, literal_out_of_range: bool = False) -> int:
    return cast_int(value, "u32", literal_out_of_range=literal_out_of_range)


def cast_u64(value: int, *, literal_out_of_range: bool = False) -> int:
    return cast_int(value, "u64", literal_out_of_range=literal_out_of_range)


def cast_u128(value: int, *, literal_out_of_range: bool = False) -> int:
    return cast_int(value, "u128", literal_out_of_range=literal_out_of_range)


def int_in_range(value: int, ty: str, target_width: int | None = None) -> bool:
    lo, hi = _int_range(ty, target_width)
    return lo <= value <= hi


# ---------------------------------------------------------------------------
# M3: BTreeMap and HashSet helpers (Python backend)
# ---------------------------------------------------------------------------


class _BTreeMap(dict):
    """BTreeMap representation: dict with sorted iteration semantics."""

    def sorted_items(self):
        return [(k, self[k]) for k in sorted(self.keys())]


def btreemap_new():
    return _BTreeMap()


def btreemap_insert(m, k, v):
    had = k in m
    prev = m.get(k)
    m[k] = v
    return _Option.some(prev) if had else _Option.none()


def btreemap_insert_with_prev(m, k, v):
    had = k in m
    prev = m.get(k)
    m[k] = v
    return _Option.some(prev) if had else _Option.none()


def btreemap_get(m, k):
    if k in m:
        return _Option.some(m[k])
    return _Option.none()


def btreemap_remove(m, k):
    if k in m:
        return _Option.some(m.pop(k))
    return _Option.none()


def btreemap_contains(m, k):
    return k in m


def btreemap_len(m):
    return len(m)


def btreemap_is_empty(m):
    return len(m) == 0


def btreemap_keys(m):
    return [k for k in sorted(m.keys())]


def btreemap_values(m):
    return [m[k] for k in sorted(m.keys())]


def btreemap_iter(m):
    return [(k, m[k]) for k in sorted(m.keys())]


def btreemap_first_key_value(m):
    if not m:
        return _Option.none()
    key = min(m.keys())
    return _Option.some((key, m[key]))


def btreemap_pop_first(m):
    if not m:
        return _Option.none()
    key = min(m.keys())
    return _Option.some((key, m.pop(key)))


def btreemap_range(m, start, end, inclusive_end):
    keys = sorted(m.keys())
    if start is not None:
        keys = [key for key in keys if key >= start]
    if end is not None:
        keys = [key for key in keys if (key <= end if inclusive_end else key < end)]
    return [(key, m[key]) for key in keys]


class _BTreeEntry:
    def __init__(self, mapping, key):
        self.mapping = mapping
        self.key = key

    def or_insert(self, value):
        if self.key not in self.mapping:
            self.mapping[self.key] = value
            return value
        return self.mapping[self.key]

    def or_insert_with(self, factory):
        if self.key not in self.mapping:
            self.mapping[self.key] = factory()
        return self.mapping[self.key]

    def or_insert_with_key(self, factory):
        if self.key not in self.mapping:
            self.mapping[self.key] = factory(self.key)
        return self.mapping[self.key]

    def and_modify(self, f):
        if self.key in self.mapping:
            f(self.mapping[self.key])
        return self


class _BTreeSlot:
    def __init__(self, mapping, key):
        self.mapping = mapping
        self.key = key

    def get(self):
        return self.mapping[self.key]

    def set(self, value):
        self.mapping[self.key] = value


class _Option:
    def __init__(self, value, is_some):
        self._value = value
        self._is_some = is_some

    def __repr__(self):
        # See the sibling class in `translator.py`: printing an object address
        # makes `{}`/`{:?}` depend on the allocator, not on the program.
        return f"Some({self._value!r})" if self._is_some else "None"

    @staticmethod
    def some(v):
        return _Option(v, True)

    @staticmethod
    def none():
        return _Option(None, False)

    def is_some(self):
        return self._is_some

    def is_none(self):
        return not self._is_some

    def unwrap(self):
        if not self._is_some:
            raise RuntimeError("called `Option::unwrap()` on a `None` value")
        return self._value

    def unwrap_or(self, default):
        return self._value if self._is_some else default

    def unwrap_or_else(self, f):
        return self._value if self._is_some else f()


def _iter_next(it):
    """Advance an iterator and report exhaustion as ``Option``.

    ``Iterator::next`` returns ``None`` in the source language, so the Python
    backend has to convert ``StopIteration`` at the one place where it can be
    caught: a helper, not an expression.
    """
    try:
        return _Option.some(next(it))
    except StopIteration:
        return _Option.none()


def _gen_resume(g):
    """`g.resume()` on the python lane: one step, exhaustion as ``Option``."""
    try:
        return _Option.some(next(g))
    except StopIteration:
        return _Option.none()


def _gen_send(g, value):
    """`g.send(v)` on the python lane: resume with a value."""
    try:
        return _Option.some(g.send(value))
    except StopIteration:
        return _Option.none()


def btreemap_entry(m, k):
    return _BTreeEntry(m, k)


def btreemap_get_mut(m, k):
    if k in m:
        return _Option.some(_BTreeSlot(m, k))
    return _Option.none()


def hashset_new():
    return set()


def hashset_insert(s, v):
    before = len(s)
    s.add(v)
    return len(s) != before


def hashset_contains(s, v):
    return v in s


def hashset_remove(s, v):
    if v in s:
        s.remove(v)
        return True
    return False


def hashset_len(s):
    return len(s)


def hashset_is_empty(s):
    return len(s) == 0


def hashset_iter(s):
    return list(s)


def hashset_is_subset(left, right):
    return all(value in right for value in left)


def hashset_get_mut(s, v):
    """Copy-at-Python-boundary `get_mut`: return the present element or None."""
    if v in s:
        return _Option.some(v)
    return _Option.none()


def _iflet_match(opt, then_fn, else_fn):
    # Duck typing: accept any Option-like object with is_some()/unwrap().
    # translator.py and runtime.py each define their own _Option class,
    # so isinstance against either one would miss the other.
    if hasattr(opt, "is_some") and hasattr(opt, "unwrap") and opt.is_some():
        return then_fn(opt.unwrap())
    return else_fn()


def _saturating_op(
    left, right, op: str, ty: str | None = None, target_width: int | None = None
):
    """Zig-style saturating arithmetic (+|, -|, *|) clamping to target integer bounds."""
    if op == "+":
        raw = left + right
    elif op == "-":
        raw = left - right
    elif op == "*":
        raw = left * right
    else:
        raise ValueError(f"unsupported saturating op {op!r}")

    if ty is None or ty not in (*_INT_SPECS, "isize", "usize"):
        # Default to i64 bounds when unannotated
        ty = "i64"
    lo, hi = _int_range(ty, target_width)
    if raw < lo:
        return lo
    if raw > hi:
        return hi
    return raw


#: Scalar storage of a union field: kind -> (byte width, struct code).
_UNION_KINDS: dict[str, tuple[int, str]] = {
    "i8": (1, "b"),
    "i16": (2, "h"),
    "i32": (4, "i"),
    "i64": (8, "q"),
    "u8": (1, "B"),
    "u16": (2, "H"),
    "u32": (4, "I"),
    "u64": (8, "Q"),
    "usize": (8, "Q"),
    "isize": (8, "q"),
    "f32": (4, "f"),
    "f64": (8, "d"),
    "bool": (1, "?"),
}


class _UnionBase:
    """Byte storage for a C-style union on the Python backend (SPEC 8.23.14).

    Every field starts at offset 0, so a write stores the field's bytes and a
    read reinterprets them. That is the same contract C gives: reading a field
    other than the one last written is not a conversion, it is a reinterpretation
    of the same bytes. Implementing it this way keeps the Python backend honest
    instead of storing fields side by side as if they were independent.
    """

    __slots__ = ("_buf",)

    _KINDS: ClassVar[dict] = {}
    _SIZE: ClassVar[int] = 0

    def __init__(self, **values: object) -> None:
        object.__setattr__(self, "_buf", bytearray(type(self)._SIZE))
        if len(values) != 1:
            raise TypeError(
                f"union {type(self).__name__} needs exactly one field, "
                f"got {len(values)}"
            )
        for name, value in values.items():
            self._write(name, value)

    def _write(self, name: str, value: object) -> None:
        kind = type(self)._KINDS.get(name)
        if kind is None:
            raise TypeError(f"union {type(self).__name__} has no field {name!r}")
        _width, code = _UNION_KINDS[kind]
        if kind == "bool":
            value = bool(value)
        packed = struct.pack("<" + code, value)
        buf = object.__getattribute__(self, "_buf")
        buf[0 : len(packed)] = packed

    def _read(self, name: str) -> object:
        kind = type(self)._KINDS.get(name)
        if kind is None:
            raise TypeError(f"union {type(self).__name__} has no field {name!r}")
        _width, code = _UNION_KINDS[kind]
        buf = object.__getattribute__(self, "_buf")
        return struct.unpack_from("<" + code, buf, 0)[0]

    def _copy(self) -> _UnionBase:
        clone = object.__new__(type(self))
        object.__setattr__(
            clone, "_buf", bytearray(object.__getattribute__(self, "_buf"))
        )
        return clone

    def __repr__(self) -> str:
        fields = ", ".join(f"{name}=?" for name in type(self)._KINDS)
        return f"{type(self).__name__}({fields})"
