# Fast differential fuzzing

`tools/fast_fuzz.py` answers one question as cheaply as possible: for a program
the front end accepts, do the lanes that read the shared IR agree with each
other? Two lanes reading the same IR make a free oracle — no golden files, no
expected stdout to maintain.

The budget the driver is built around is **50 000 cases in five minutes on a
two-core machine**. On the reference VM (`nproc=2`) a 50 000-case Python-lane
run takes about 160 s at ~315 cases/s, so the budget holds with room to spare;
the C-lane mode is far slower because every case pays a `cc` build.

## Two oracles, two speeds

| mode | oracle | cost | typical rate |
| --- | --- | --- | --- |
| default | shared Python lane vs `backends/python` (the reference) | in-process, no compiler | ~300/s |
| `--c99-every N` | shared Python lane vs shared C99 lane, built with `cc` and run | one `cc` build per sampled case | ~30/s |

The Python-lane mode is the fast pass: it catches lowering defects and the
Python lane's own divergence from the reference. The C99 mode is where the
young lane lives, so it is where the defects are; sampling keeps the cost
bounded. Zig is not fuzzed: `zig build-exe` costs seconds per case, so it
belongs to the corpus tests, not to a 50 000-case sweep.

Both oracles require the reference to *accept* the program: a mutation that
trips the reference's type checker is counted as `reference_refused` and
dropped, because the lanes are lowerings, not checkers. For the same reason a
lane that hangs on a program the reference rejects at run time is counted as
`invalid_hang`, not as a hang bug.

## The pieces

- `tools/fuzz_targets.py` — 27 seed programs, each tagged with the lowering
  features it reaches, plus seven mutations (`numbers`, `strings`, `optional`,
  `try`, `compare`, `method`, `conditions`). One case in ten is the untouched
  seed. `generate_case(seed, index)` is deterministic: the same pair always
  yields the same bytes, so a candidate is reproducible from its index alone.
  A mutation that produces an ungrammatical program is discarded and replaced
  by a smaller one, so the sample is not wasted on `parse_error`.
- `tools/fuzz_cache.py` — the coverage cache. `discover_targets` reads the
  branch labels out of the IR and the lanes (`ir:SLet`, `python:expr_chain`,
  `c99:chain_body`, …) and `source_hash` hashes `compiler/lowering/**/*.py`.
  When the hash moves the labels are rebuilt, hits on labels that still exist
  survive, and a label that appears for the first time arrives *uncovered* —
  which is how a newly added method becomes a fuzzing target without being
  told. The cache lives in `build/fuzz/coverage.json`: a run artifact, not a
  repository file.
- `tools/fast_fuzz.py` — the driver. Cases go to a `multiprocessing` pool in
  chunks of 64; each worker records which lane methods ran by wrapping them,
  and the parent merges those hits back into the cache. Artifacts land in
  `build/fuzz/<run>/`: one `.poly` per distinct fingerprint, `index.json`, and
  `report.md`.
- `tools/fuzz_allow.json` — drifts the report calls expected, with the reason
  they are known (today: the exception surface, which the reference refuses by
  design).

## Commands

```sh
tools/fast_fuzz.py --cases 50000 --seconds 300            # the five-minute pass
tools/fast_fuzz.py --cases 3000 --seconds 240 --c99-every 1   # the C-lane pass
tools/fast_fuzz.py --baseline                             # every seed, one line each
tools/fast_fuzz.py --cases 200 --json                     # machine-readable bugs
```

`make fuzz-fast`, `make fuzz-deep` and `make fuzz-baseline` wrap the first
three. `--baseline` is the useful one after a change: it runs the untouched
seeds and prints a parity table, with a disagreement written out to
`build/fuzz/baseline/` as a `.poly` file.

## Reading a candidate

A candidate's fingerprint is `sha1(kind|feature|slug(detail))`, so the same
defect reached by two mutations is one line, not two. The kinds are:

| kind | what it means |
| --- | --- |
| `lower_crash` / `emit_crash` | an exception escaped the lane |
| `lane_refuses` | the lane refused a program the reference ran |
| `lane_hang` | the lane did not finish a program the reference finished |
| `ir_gap` | IR nodes the generic report has no lowering for |
| `runtime_divergence` | one side raised, the other did not |
| `stdout_mismatch` | both finished, the printed bytes differ |
| `c99_emit_crash` / `c99_build` / `c99_run` / `c99_hang` / `c99_mismatch` | the C lane's share of the same three questions |

Every candidate is written out as a `.poly` file and can be replayed with
`polyglot run`; `polyglot lowering emit <file> --lane c99` prints the C the
lane produced, which is usually enough to see the defect.

## What the first runs found

The 2026-12-13 sweep found six defects; five are fixed in the same change and
one is recorded open in `NOTES.md`:

1. C redefinition under `let` shadowing (`shadowing` seed).
2. A bare `None` argument emitted as `_pl_opt_unknown_none()`, not the callee's
   `Option<i64>` (the `iflet` seed).
3. A C99 Vec helper preamble that named `_PlOpt_i64` without defining it, so
   any program that used `Vec` but not `Option` failed to compile.
4. An optional-chain index step that read past the buffer instead of answering
   `None`, returning heap garbage.
5. Python-lane integer `/` and `%` using Python's floor semantics instead of
   Rust's truncation (`-7 / 2` printed `-3.5`, the reference `-3`).
6. Block-scoped `let` shadowing still leaking into the outer scope in the
   Python lane and the reference, while the C lane scopes it correctly —
   recorded open, because the fix spans both lowerings.

## Limits worth knowing

- A lane refusing a construct the reference supports is a capability gap, not
  a bug, until the lane claims that construct; the report separates the two.
- The C99 oracle compares stdout *and* the value `main` returns, because the
  C driver prints the return value itself.
- The driver never runs the reference's `main` through its own guard path; it
  executes the compiled namespace directly, so a program that prints inside
  `main` is compared on those prints plus the return value.
