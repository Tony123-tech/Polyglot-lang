# The Python floor: 3.14.8 → 3.10

This started as a design note written while the floor was still a wall. It is now
a record of the change: what the floor actually depended on, what was built to
remove it, and which measurements back the new claim. SPEC 9.9/9.9.1–9.9.3 and
10.57 are the normative version of the same facts.

## What the old floor depended on

`diagnostics/host.py` held `MIN_VERSION = (3, 14, 8)` and the CLI called it before
parsing arguments, so an older interpreter got one `error:` line and one `help:`
line instead of a traceback. The documented reason was PEP 649: under 3.14
annotations are deferred, so `def add(a: i64) -> i64` does not resolve `i64` at
definition time. On 3.11–3.13 it does, and the module raises
`NameError: name 'i64' is not defined` before `@inline_lang` can read its source.

That reasoning was correct but incomplete. Reading the code showed the decorator
never needs annotation *objects*: `compiler/core/inline_lang.py` re-parses the
function's source and unparses the annotation nodes itself. So what mattered was
evaluation timing, not 3.14-specific semantics — and evaluation timing is a
future-import away on older interpreters.

What the note missed was grammar. The source was also written in 3.14-only
syntax, which no amount of annotation shimming would fix.

## What was actually needed

| Layer | Blocker | Fix |
| --- | --- | --- |
| Grammar | PEP 758 bare-tuple `except`, PEP 695 `type X = …` and `def f[T]`, PEP 701 nested same-quote f-strings — 25 modules failed `python3.10 -m compileall` | rewrite to 3.10 grammar; `[tool.ruff] target-version = "py310"` keeps it that way |
| Annotations | eager evaluation on 3.10–3.13 | `from __future__ import annotations` in every module (two test modules lacked it) |
| `tomllib` (3.11) | nine modules read `pyproject.toml` | `_compat.py` re-exports `tomllib` or `tomli`; `tomli` is a conditional dependency below 3.11 |
| `typing.Self` (3.11) | nine modules use it as an annotation | `_compat.py` falls back to a `TypeVar`, safe because the annotation is never evaluated |
| Declared floor | `requires-python`, `MIN_VERSION`, refusal text, README/GUIDE/SPEC | one commit moves them together |

Option B from the original note (the future-import shim) was the right shape, but
it had to be paired with a grammar pass — the note treated the floor as
"evaluation timing, not 3.14-only syntax", and the `compileall` audit disproved
that within seconds.

## The measured matrix

`pytest -q -m "(core_only and not slow) and not jit and not integration and not generated_heavy"`, one run per interpreter, same tree:

| Interpreter | Result |
| --- | --- |
| 3.10.12 | 449 passed, 21 skipped |
| 3.11 | 449 passed, 21 skipped |
| 3.12 | 449 passed, 21 skipped |
| 3.13 | 449 passed, 21 skipped |
| 3.14.8 (full fast lane) | 2901 passed, 92 skipped |

The CI `compat` job runs that selection across 3.10–3.13 and is blocking; the
3.14 job still owns the full fast and slow lanes.

## What this exposed

The native backend cached by source hash alone, so a 3.14 `libpolyglot_native.so`
was handed to a 3.10 process: `undefined symbol: PyErr_SetRaisedException` at
import, reported as an `INTERNALERROR` during collection rather than as a stale
cache. The cache key now carries an ABI tag (`cp310-linux-x86_64`), the manifest
records it, `_is_built` rejects a foreign entry, and a `target/` directory is only
warmed from a build made for the same interpreter. Builds also pin
`PYO3_PYTHON` to `sys.executable`, because PyO3 otherwise links against whichever
`python3` is first on `PATH` — on the build machine that was 3.12.

This is the general lesson: a version matrix tests the code, but a *cache* is
what silently converts a version-independent artefact into a version-specific
one. The matrix caught it only because the second interpreter was run in the same
session as the first.

## What would move the floor again

Not "nothing" — the next floor question should start from the same audit:

- `python3.9 -m compileall` clean, and a lint target at `py39`, before any
  behavioural work;
- a measured `core_only` run on 3.9, not an inference from 3.10 passing;
- the dependency floor checked the same way: `lazyscan`, `pytest`, `ruff` and
  `wasmtime` each have their own `Requires-Python`.

Until then 3.10 is the floor, and the refusal for anything older is a syntax
question rather than a behaviour one.
