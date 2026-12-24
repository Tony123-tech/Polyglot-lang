"""A safety net Zig refuses to compile when it is dead code.

The zig lane lowers a value block to a labelled block and used to end it with an
unconditional `unreachable;` so a path that falls out of the label is loud. When
every arm of the block already `break :label ...`, that statement sits after a
break: Zig calls it "unreachable code" and fails the build. The net has to be
emitted only where a path can actually fall out.

Both halves are pinned here, because dropping the net everywhere would trade a
build failure for a silently void block.
"""

from __future__ import annotations

from compiler.lowering import driver

VALUE_IF = """fn pick(c: bool) -> i64 {
    let v = if c { 1 } else { 2 };
    v
}

fn main() {
    println!("{}", pick(true));
}
"""

MATCH_WITH_CATCH_ALL = """fn pick(n: i64) -> i64 {
    let v = match n {
        1 => 10,
        _ => 20,
    };
    v
}

fn main() {
    println!("{}", pick(1));
}
"""

OPTION_MATCH = """fn pick(maybe: Option<i64>) -> i64 {
    let v = match maybe {
        Some(x) => x,
        None => 0,
    };
    v
}

fn main() {
    println!("{}", pick(Some(3)));
}
"""


def zig(source: str) -> str:
    return driver.emit(driver.lower_text(source), "zig", source_name="net.poly")


def test_an_exhaustive_value_if_carries_no_dead_statement():
    text = zig(VALUE_IF)
    assert "break :_blk" in text
    assert "unreachable; }" not in text


def test_a_match_with_a_catch_all_carries_no_dead_statement():
    text = zig(MATCH_WITH_CATCH_ALL)
    assert "else if" in text, "an integer match lowers to an if ladder"
    assert "unreachable; }" not in text


def test_a_match_without_a_catch_all_keeps_the_net():
    text = zig(OPTION_MATCH)
    assert "unreachable; }" in text, "a ladder that can fall out still needs the net"


def test_the_net_never_follows_a_break():
    """The defect itself: a statement right after a `break :label`."""
    for source in (VALUE_IF, MATCH_WITH_CATCH_ALL, OPTION_MATCH):
        text = zig(source)
        for line in text.splitlines():
            marker = "break :"
            position = line.find(marker)
            while position != -1:
                rest = line[position:]
                break_at = rest.find(";")
                if break_at != -1:
                    after = rest[break_at + 1 : break_at + 14]
                    assert "unreachable" not in after, line
                position = line.find(marker, position + 1)
