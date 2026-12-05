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

## Why convention, refactor and warning classes are not

They would make pylint a second style authority next to ruff and the formatter,
and the two disagree often enough that the result is a disable list nobody
reads. If a `too-many-branches` needs splitting, the PR review says so; a
machine saying it 400 times is not a gate.

## Attributes declared rather than papered over

`pyproject.toml` under `[tool.pylint.typecheck]` lists the dynamic members
(`inspect.CO_*`, `sys.monitoring.*`) so that a message about them is a real
message rather than noise. Two call sites still carry a scoped
`# pylint: disable=no-member` because the receiver is a local name (`monitoring`)
that no pattern can match; both sit in `runtime/hotpatch/frames.py`, both name
the reason.

## If you want more

Turn a class on for a single module with `--disable=all --enable=C,R` on that
path and fix it there. A repository-wide switch is how this file got written in
the first place.
