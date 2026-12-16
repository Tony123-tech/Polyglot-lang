# Auto-fix bot

`tools/bugfix_bot.py` is a repository-local tool, not a remote service. It runs
a strict pylint pass, classifies every finding by risk, and applies only
conservative, AST-checked edits. It is deliberately narrower than "an AI that
rewrites code": it fixes mechanical defects and leaves semantic changes to a
person.

## What it can change

| Risk | Symbols | Behavior |
| --- | --- | --- |
| safe | `unused-import`, `unused-variable`, `unnecessary-pass`, `unreachable`, `pointless-statement` | may be applied and committed with `--auto-approve-safe` |
| medium | `unused-argument`, `broad-except`, `used-before-assignment`, `redefined-outer-name` | reported only |
| high | `no-member`, `undefined-variable`, `not-callable`, all `E`/`F` pylint messages | reported only |

The safe fixes are guarded:

- an import is removed only at module level, only from a standard-library root
  on the allowlist, and only when the name is not in `__all__`;
- relative imports, `__future__` imports and `__init__.py` re-exports are left
  alone;
- an unused local is renamed to `_`; function arguments, `global`/`nonlocal`
  names, class attributes and files that call `locals`/`globals`/`eval`/`exec`
  are left alone;
- a `pass` is removed only when it is the sole token on its line and the block
  has another statement;
- unreachable statements are removed only after a `return`, `raise`, `break`
  or `continue` in the same body;
- a pointless statement is removed only for a bare name or constant, never for
  a call, attribute, subscript or docstring;
- tests, docs, the standard library, GUI presenters and the bot itself are
  protected paths.

Every edit is parsed again before it is written. If two edits overlap, one is
deferred to the next run instead of guessing.

## Commands

```sh
# Strict pylint audit; never edits. JSON lands in build/bugfix/pylint.json.
python tools/bugfix_bot.py lint-audit
python tools/bugfix_bot.py lint-audit api runtime --limit 40
python tools/bugfix_bot.py lint-audit --fail-on high

# Read an existing report and apply safe fixes with the fast gate.
python tools/bugfix_bot.py fix --report build/bugfix/pylint.json --gate fast

# Preview only; no file is written and no gate runs.
python tools/bugfix_bot.py fix --dry-run

# Apply safe fixes and commit them, but only from a clean work tree.
python tools/bugfix_bot.py fix --auto-approve-safe --gate fast
```

`fix` reads a fresh report when `--report` is omitted. `--code W0611` limits a
run to one symbol or message id. `--gate syntax` compiles changed files only;
`--gate fast` runs `make check-fast`; `--gate none` skips validation and should
be used only for a smoke test.

## Failure and rollback

Before writing, the bot stores the exact bytes of every changed file. If the
gate fails, it restores those bytes and returns non-zero. The report in
`build/bugfix/last_report.json` keeps the attempted edits, skipped findings,
gate result and commit hash. A failed run never leaves a half-edited tree.

`--auto-approve-safe` refuses to start when tracked files in `git status --porcelain --untracked-files=no` are non-empty.
That prevents the bot from committing a person's unrelated work alongside its
own edits. A successful commit uses the message `autofix: <symbols>` unless
`--commit-message` overrides it.

## Why pylint is not a semantic oracle

Pylint sees Python objects, not the Polyglot type checker or lowering. A
`used-before-assignment` warning in Python is not automatically a Polyglot
`E019`, and a `no-member` warning says nothing about an IR node's contract.
The bot therefore treats every semantic or structural warning as review-only.
The compiler's own tests and `make check-fast` remain the authority.

## Make target

```sh
make bugfix-lint
```

This runs the strict audit into `build/bugfix/pylint.json` and prints a risk
summary. It is part of `make check`; `check-fast` stays quick and does not run
the full audit.

The current safe fixer set is intentionally small. Expand it only with a new
test in `tests/test_bugfix_bot.py` and a guard that explains why the edit
cannot change behavior.
