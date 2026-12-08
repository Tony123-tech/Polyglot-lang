# pylint: what is gated, what is not

`pylint -E` is a gate: it runs in `tools/finish.py`, in `make check` and in CI,
next to ruff. Nothing else from pylint is gated, and a full `pylint` run is not
expected to be clean.

## Why errors and fatals only

Ruff covers the pyflakes half of static error checking. What it cannot see is a
symbol that only exists when the program runs, and this repository is built out
of them: `sys.monitoring` (3.12+, imported lazily), `ctypes` bindings, a
package `__getattr__`, generated Rust/Zig symbols loaded at solve time. A
`no-member` on those is a real bug class — a typo in an attribute name reaches
the user as an `AttributeError` at the worst moment — and it is exactly the
class a second linter is worth paying for.

The gate paid for itself on its first run: the type inferrer called
`self._infer_block` on a `while let` body, and the method is named
`_walk_block`, so every `while let` loop raised `AttributeError` before it
could report a diagnostic. Nothing in the suite had ever run one.

## Why convention, refactor and warning classes are not

They would make pylint a second style authority next to ruff and the formatter,
and the two disagree often enough that the result is a disable list nobody
reads. If a `too-many-branches` needs splitting, the PR review says so; a
machine saying it 400 times is not a gate.

## Attributes declared rather than papered over

`pyproject.toml` under `[tool.pylint.typecheck]` lists the dynamic members by
name — `inspect.CO_*` and the five `sys.monitoring` entry points this repository
calls — so that a message about them is a real message rather than noise. A
wildcard (`sys.monitoring.*`) was the first version and it hid the interesting
half: a planted `sys.monitoring.bogus(1)` passed silently, where the named list
reports `E1101` and exits 2. Where the receiver is a local name no pattern can
match, the suppression is scoped to the function that needs it and names its
reason: `runtime/hotpatch/frames.py` keeps one pair for `install()` and one for
`uninstall()`, because the two methods reach the same 3.12+-only API through a
local alias.

## If you want more

Turn a class on for a single module with `--disable=all --enable=C,R` on that
path and fix it there. A repository-wide switch is how this file got written in
the first place.
