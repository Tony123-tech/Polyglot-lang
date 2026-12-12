"""R1-3: `with` record update and `#[extend]` methods."""

from __future__ import annotations

import contextlib
import io

import pytest

from backends.errors import UpdateExtensionError
from backends.registry import get_backend
from compiler.core.lexer import lex
from compiler.core.parser import parse


def run(source: str) -> list[str]:
    ns = get_backend("python", trusted=True).compile(parse(lex(source)))
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        ns["main"]()
    return [line for line in out.getvalue().splitlines() if line.strip()]


def test_with_builds_a_new_value_and_leaves_the_base_alone() -> None:
    assert run(
        """
struct Point { x: i64, y: i64 }

fn main() {
    let p = Point { x: 1, y: 2 };
    let q = p with { x: 9 };
    println!("{} {}", q.x, q.y);
    println!("{} {}", p.x, p.y);
}
"""
    ) == ["9 2", "1 2"]


def test_with_can_change_several_fields() -> None:
    assert run(
        """
struct Point { x: i64, y: i64 }

fn main() {
    let p = Point { x: 1, y: 2 };
    let q = p with { x: 3, y: 4 };
    println!("{} {}", q.x, q.y);
}
"""
    ) == ["3 4"]


def test_an_unknown_field_is_refused() -> None:
    with pytest.raises(UpdateExtensionError) as raised:
        get_backend("python", trusted=True).compile(
            parse(
                lex(
                    """
struct Point { x: i64 }
fn main() { let p = Point { x: 1 }; let q = p with { z: 2 }; }
"""
                )
            )
        )
    assert raised.value.code == "E016"
    assert "z" in str(raised.value)


def test_an_extend_block_adds_a_method() -> None:
    assert run(
        """
struct Point { x: i64, y: i64 }

#[extend]
impl Point {
    fn norm2(self) -> i64 { self.x * self.x + self.y * self.y }
}

fn main() {
    let p = Point { x: 3, y: 4 };
    println!("{}", p.norm2());
}
"""
    ) == ["25"]


def test_the_extension_method_reaches_the_native_lane() -> None:
    from backends.rust.codegen import RustCodegen

    text = RustCodegen().generate(
        parse(
            lex(
                """
struct Point { x: i64 }

#[extend]
impl Point {
    fn twice(self) -> i64 { self.x * 2 }
}

fn main() { let p = Point { x: 5 }; println!("{}", p.twice()); }
"""
            )
        )
    )
    assert "fn twice" in text


def test_a_non_struct_base_is_refused() -> None:
    """`with` replaces fields, so a value with no fields is E016, not a crash.

    Before, `xs with { len: 1 }` emitted a read of `len` off the value and the
    program died with a codeless `AttributeError: list has no field 'len'`.
    """
    with pytest.raises(UpdateExtensionError) as raised:
        run(
            """
fn main() {
    let xs = [1, 2];
    let ys = xs with { len: 1 };
}
"""
        )
    assert raised.value.code == "E016"
    assert "`with` needs a struct, but `Vec` is not one" in str(raised.value)

    with pytest.raises(UpdateExtensionError) as raised:
        run(
            """
fn main() {
    let n: i64 = 1;
    let m = n with { x: 2 };
}
"""
        )
    assert raised.value.code == "E016"
    assert "`i64` is not one" in str(raised.value)


def test_two_extend_blocks_may_not_declare_the_same_method() -> None:
    """Two `#[extend]` blocks on one type with one name is E016 (SPEC 14.6).

    Before, the later block silently replaced the earlier helper, so the
    program ran the second body with no diagnostic at all.
    """
    with pytest.raises(UpdateExtensionError) as raised:
        run(
            """
struct S { n: i64 }

#[extend]
impl S {
    fn twice(self) -> i64 { self.n * 2 }
}

#[extend]
impl S {
    fn twice(self) -> i64 { self.n * 3 }
}

fn main() {
    let s = S { n: 2 };
    println!("{}", s.twice());
}
"""
        )
    assert raised.value.code == "E016"
    assert "two `#[extend]` blocks declare `twice` on S" in str(raised.value)


def test_a_field_and_a_method_may_share_a_name() -> None:
    """`p.name` and `p.name()` are different spellings, so both may exist."""
    assert run(
        """
struct User { name: String }

#[extend]
impl User {
    fn name(self) -> String { self.name.clone() }
}

fn main() {
    let u = User { name: String::from("ada") };
    println!("{} {}", u.name, u.name());
}
"""
    ) == ["ada ada"]
