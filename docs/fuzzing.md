# Fuzzing the shared lowering

Two lanes read one IR, so a program both accept is a free oracle: compare what
they print and return, and a disagreement is either a lowering defect or a
missing check. No golden files, no expected output to maintain.

There are two drivers. `tools/fuzz_driver.py` is the layered one: it keeps a
state store, weighs seeds by what the store knows, runs the expensive checks
only on cases that survive the cheap ones, and writes an executable artifact
per defect. `tools/fast_fuzz.py` is the older single-funnel sweep; it still
works and is kept because it is the cheapest possible baseline.

The budget is **50 000 cases in five minutes on a two-core machine**. On the
reference VM (`nproc=2`) the layered fast pass ran 50 000 cases in 246 s
(203 cases/s), so the budget holds with room to spare. The C lane is where the
defects are and it is far slower: one `cc` build per sampled case caps it near
30 cases/s.

## The funnel

Every case is asked the cheapest question that can still catch something.

| layer | checks | cost | when |
| --- | --- | --- | --- |
| 1 | `value_mismatch`, `lane_hang`, `runtime_divergence`, `reference_divergence`, `emit_crash` | in-process, milliseconds | every case |
| 2 | `false_diag` (reference refused, lane ran), `unchecked_error` (lane emitted broken Python) | one extra reference compile, only on layer-1 agreement | every case |
| 3 | `c99_mismatch`, `c99_build`, `sanitizer_fail` | one `cc` build, optionally ASan/UBSan | sampled, `--mode deep` |

The order matters: paying a `cc` build on the ~80% of cases whose run already
agrees would take the pass from hundreds of cases a second to single digits.
Layer 2 exists because a run comparison cannot see a missing check: a program
the reference refuses but the lane happily executes prints the right thing, and
agreement is exactly the wrong answer.

One class is reported but not counted as a lane's bug: when the reference
accepts a program and *then* dies inside its own generated code (`oracle_hole`,
typically `TypeError` or `AttributeError`), both sides lost the same way and
the defect is in the shared front end, not in a lowering. Charging it to
`python:*` labels would be a lie about where the bug lives.

## The store

`build/fuzz/state.json` — a run artifact, not a repository file — remembers one
record per label with a state machine:

```
uncovered → covered → pending_revalidate → known_bug → fixed
```

* `uncovered` — never reached. Highest priority.
* `covered` — reached and clean under a recorded compiler hash.
* `pending_revalidate` — reached before, but the lowering changed since; the
  old hit no longer means what it did.
* `known_bug` — a fingerprint is charged to this label. A live fingerprint
  lifts it above a never-touched label: base 0.85 plus 0.1.
* `fixed` — the label's defect was closed by hand; still worth a revisit.

A documented drift (`expected`, from `tools/fuzz_allow.json`) still revalidates
the labels it hits: a known refusal is a coverage fact, not a clean output
match, so the Python-only exception surface does not leave a permanent
`pending_revalidate` debt.

Priority is four forces in order: the state's base, the fingerprint bonus, a
hot density, and idle time. Density is measured in **bugs per thousand cases**
and gated at `MIN_SAMPLES = 100` and `0.25 bugs per thousand cases` (one root
cause per four thousand cases): a first-run `1 bug / 1 case` hit must not look
hot, and a per-case rate is unreadable at 50k cases where a real root cause
appears a handful of times. A timeout is re-run once, serially, before it is
believed: on a loaded two-core box the alarm occasionally fires late on a case
that finishes in five milliseconds, and a hang is expensive to believe. Idle
time adds `DECAY_STEP` per run past `DECAY_RUNS` up to `DECAY_CAP`, so a quiet
label returns to the schedule without ever beating a live defect. A seed's
weight is `0.25 + 0.55 * mean + 0.20 * peak` over the labels its tag list
reaches: a plain `max` was the earlier rule and it was a trap, because one
untouched label made every seed equal.

Three hashes decide what survives a change:

| hash | covers | when it moves |
| --- | --- | --- |
| `schema_version` | the store's shape | a structural change wipes the store |
| `targets_hash` | `fuzz_targets.py`, `fuzz_cache.py` | every hit is dropped: it answered a different question |
| `compiler_hash` | `compiler/lowering/**/*.py` | hits are kept but every clean label becomes `pending_revalidate` |

That third row is the point: a compiler change must not leave labels marked
clean when nothing has re-run them, and must not throw away the knowledge
either.

Coverage is counted against what a mode can reach, not against everything
discovered: `zig:` labels are never fuzzed and `c99:` labels only run in deep
mode, so the fast denominator is `base`, `python` and `ir`. Without that split a
healthy fast pass looked like 12% coverage when 71% of its reachable labels had
been hit. The `ir:` labels were unreachable for a second reason — only lane
methods were wrapped, so no `ir:` label could ever be marked — and the driver
now also wraps each IR node's constructor, which turns "this node was
constructed" into the hit.

Measured on a 50k fast run (2 workers, 243.6s, 205/s): 119 labels in scope,
84 reached (71%), 57 of 96 `ir:` labels constructed, 2 root causes
(`false_diag` on a non-`mut` rebind and on `.x` off an `Option`). Seed weights
spanned 0.79–1.01 with 20 distinct values across 27 seeds — the scheduler
actually ranks now — and exactly one label cleared the hot gate
(`python:stmt_guard_bind`, 0.32 bugs per thousand cases).

## The FFI boundary

A library language is fuzzed at two seams, and only one of them exists today.

The checker itself is fuzzed: `tests/test_ffi_surface.py` mutates
`examples/ffi/math.poly` 120 times and asserts that `check_source` either
returns findings or raises the parser's own error — never an unhandled
`KeyError` from a shape the mutator invented. A checker that crashes on the
input it is meant to judge is worse than no checker.

The signature contract is also a gate: `make ffi-check` (and `make check`)
refuses any `pub fn` in `examples/ffi` that the contract in `docs/ffi.md`
cannot export. That is signature drift, not a compiler bug, so it fails the
build instead of becoming a fuzz candidate with a fingerprint.

What is **not** fuzzed yet is the bridge: calling the generated Python module
with extreme arguments and comparing against the lane's direct result. The
bridge does not exist, so there is nothing to call; the plan is to reuse the
existing three layers once it does, with a `ffi_mismatch` kind.

## Artifacts

The fast driver writes each distinct fingerprint twice: a flat
`build/fuzz/candidates/<kind>_<fingerprint>.poly` to read, and a directory that
can be rerun. The report is not the only record, because a report that names
files the next sweep rewrites leaves nothing behind -- an early 50 000-case run
reported seven bugs whose cases were gone before they were read.

Each distinct fingerprint gets `build/fuzz/cases/<kind>_<fingerprint>/`:

- `source.poly` — the program that failed;
- `manifest.json` — kind, layer, detail, seed, index, mutations, both hashes,
  the run number, and the labels the defect is charged to;
- `lane.log`, `reference.log` — what each side did;
- `reproduce.sh` — runs `check`, `run`, both `lowering emit` lanes, and the C
  build, so the case reproduces without this driver;
- `minimized.poly` — only with `--minimize`: a line/literal delta reduction
  that keeps the same fingerprint.

`reproduce.sh` takes `REPO=/path/to/polyglot-lang` when the case was copied out
of the checkout, and `POLY=` to point at a specific interpreter; with neither it
walks up from the case looking for `api/cli.py`.

`cases/` accumulates across sweeps: a directory is keyed by fingerprint, so a
later run adds to it rather than replacing it, and `--replay` reads everything
there.

`index.json` also records the host (`cpus`, `workers`, `load`), because a
wall-clock budget makes the machine part of the verdict.

The minimizer knows nothing about the language. It deletes a line or shrinks a
number and asks the oracle whether the same fingerprint comes back. That is
enough to turn a 20-line mutation into the three lines that matter, and it
avoids the git archaeology a smarter reducer would need.

## Keeping, shrinking and replaying

```sh
.venv/bin/python tools/fast_fuzz.py --seconds 300 --minimize   # keep + shrink
.venv/bin/python tools/fast_fuzz.py --replay build/fuzz/cases  # what still fails
```

`--replay` prints one line per kept case, `still` or `fixed`, and exits non-zero
while anything still fails. That is the loop a fix is verified with: break the
lane, sweep, keep the case, fix, replay, read `fixed`. It also reads the flat
`candidates/*.poly` files, so a directory from an older run is still usable.

`--minimize` costs one in-process run per attempt (`MINIMIZE_ATTEMPTS = 120`) and
is off by default. The reduction is line deletion plus literal shrinking; the
predicate is the same fingerprint coming back, so the shrink can never wander
into a different defect.

## One page across many runs

Two pages are written, and both accumulate.

`build/fuzz/report.md` is the one-run page and it keeps every run it has seen: a
new run appends a section, the totals at the top cover all of them, and the run
list is newest-first. The merge is done by union rather than by addition: labels
merge to their best state (once `covered`, always `covered`), a bug is keyed by
fingerprint and a second sighting adds a hit instead of a line, and coverage is
recomputed from the union of labels rather than summing two percentages.

`build/fuzz/report-runs.json` next to it is what makes that safe. The page is
rebuilt from it every run rather than parsed back out of prose, each entry keeps
its own section, and the oldest entries past twelve lose their section but keep
their numbers. A page written by an older compiler has no such list behind it,
so it is not guessed at: it is kept as `report.md.bak` and the new page starts
clean.

`build/fuzz/reports.md` is the campaign page, one section per campaign batch.
`history.json` next to it holds the same numbers in machine-readable form, and
both pages are written through a temp file so an interrupt cannot leave half a
page. A replay is what closes a bug: `--replay DIR --update-report` re-runs the
saved cases and marks each fingerprint `fixed` or `confirmed` on the page, and
the header then reads `distinct bugs: 2 (1 still open)` so a campaign that
fixed its only defect no longer looks like one nobody has examined.

```sh
.venv/bin/python tools/fuzz.py --explore --seconds 600 --workers 4  # append
.venv/bin/python tools/fuzz.py --report-summary                    # read, no run
.venv/bin/python tools/fuzz.py --report-reset                      # page only
.venv/bin/python tools/fuzz.py --report-overwrite                  # clean slate
```

The four report flags mean different things:

| flag | effect |
| --- | --- |
| none | append this run to `report.md` and as a new batch on `reports.md` |
| `--no-append-report` | run without touching either page; the corpus, the state and `walls.json` still grow |
| `--report-reset` | delete `history.json`, `reports.md` and its backup; the corpus and `state.json` are kept |
| `--report-overwrite` | start a fresh `report.md` from this run alone, keeping the old one as `report.md.bak` |
| `--report-summary` | print both pages (`reports.md`, then `report.md`) and exit; no fuzzing |

`--report-reset` deliberately does not touch `build/fuzz/cases/` or
`state.json`: the harvested cases are the expensive part of a campaign, and
wanting a fresh page is not the same as wanting to forget them.

Two lists on the page are sets rather than totals. Harvested seeds are keyed by
`source_digest`, the same whitespace-insensitive hash the corpus uses to drop
duplicates, so a program kept in three runs is one line with the batch it first
arrived in; a page written before schema 3 only counted them, and its count is
kept as `plus N counted by an older page` rather than thrown away. Bugs carry a
status that a replay can change:

```sh
.venv/bin/python tools/fuzz.py --replay build/fuzz/cases --update-report
```

Each case is re-run against the current tree and the verdict is folded into its
bug row: `fixed` when the case now agrees, `confirmed` while it still fails,
with `replayed_at` recording when that was last asked. A fingerprint the page
never listed is reported as `not on the page` instead of being invented, and an
explicit `--report FILE` points at another page. Without `--update-report`,
`--replay` only prints its `still` / `fixed` lines, as before.

## Interrupting, and continuing

Ctrl+C is not a reason to lose the budget. On `SIGINT` the driver stops
scheduling cases, writes a checkpoint, appends the partial batch to the page
marked `interrupted`, and says what is left:

```
907 cases in 6.9s (132/s) ...
interrupted: the budget so far is saved, and the next run continues it
campaign: build/fuzz/reports.md (report appended | total cases: 907 ...)
```

The same budget is also checkpointed every 1 000 cases and every five seconds
next to `progress.json`, so a `kill` that never reaches the handler still leaves
a state whose count is one checkpoint stale rather than absent.

`build/fuzz/resume.json` is what makes the next run cheap:

```
resuming a `fast` campaign: 907 of 5000 cases done, 4093 cases and 593s left
```

The state carries the budget (`cases_target`, `seconds_target`), how much of it
is spent (`cases_done`, `seconds_done`), the mode and the compiler version, so
the resumed run asks only for the remainder. Continuing a campaign is the
default, and the ways out are explicit:

| flag | effect |
| --- | --- |
| `--no-resume` | ignore the saved budget and ask for the full `--cases`; the file is kept |
| `--clear-resume-state` | delete the saved budget, keep the corpus and the page |
| `--report-overwrite` | a fresh page, and a fresh budget to go with it |
| `--force-append` | continue despite a compiler-version change |

A mode change is refused even with `--force-append`: `fast` and `explore` walk
different code, so half of one is not half of the other, and a resumed budget
that mixes them would be a number nobody can read. A version change is softer —
the budget is still a budget — so `--force-append` overrides it, and the page
records the version each batch ran under.

The state is cleared when the budget is spent, so a finished campaign does not
silently shorten the next one. An interrupted one stays until it is finished or
cleared.

## Corpus

`tools/fuzz_targets.py` holds 54 seed programs and seven mutations; that file
is the campaign's taste and is not edited by the fuzzer. A case that reaches a
label for the first time is copied into `build/fuzz/corpus/` and mutated on
later runs (one case in eight, by default). The corpus is capped at 256 files;
deleting the directory is the reset button.

Which harvested seed gets mutated is a weighted draw, not a rotation. A seed
the campaign has never picked is worth twice a warmed one, and after that the
energy the seed earned decides, with a floor so a cooled seed still comes back
round: a bug only a stale program can reach must not be walled off by the
seeds that arrived after it. The draw strides the wheel by the golden ratio
(`0.618…`) rather than stepping index by index, so consecutive windows land on
different seeds while the weights still decide the mix.

## Modes and commands

```sh
.venv/bin/python tools/fuzz_driver.py --cases 50000 --seconds 300   # fast pass
.venv/bin/python tools/fuzz_driver.py --mode sanity                # every seed once
.venv/bin/python tools/fuzz_driver.py --mode deep --every 8 --sanitize
.venv/bin/python tools/fuzz_driver.py --target expr_chain --cases 2000
.venv/bin/python tools/fuzz_driver.py --target 'c99:*' --mode deep  # a label family
.venv/bin/python tools/fuzz_driver.py --target @hot --cases 2000    # tight bug rate
.venv/bin/python tools/fuzz_driver.py --target @bug --cases 2000    # live fingerprints
.venv/bin/python tools/fuzz_driver.py --hot-every 5 --cases 50000   # every 5th run is hot
.venv/bin/python tools/fuzz_driver.py --baseline                    # parity table
.venv/bin/python tools/fuzz_driver.py --minimize --cases 2000        # reduce new bugs
.venv/bin/python tools/fuzz_driver.py --cases 2000 --emit-every 20    # credit c99 labels
```

`make fuzz`, `make fuzz-sanity`, `make fuzz-deep-layered`, `make fuzz-state`
and `make fuzz-baseline` wrap the common ones. `make fuzz-state` prints the
state counts and coverage without running anything.

`--target` takes three forms: a substring (`expr_chain`), a glob over label
keys (`c99:*`, `*:expr_*`), or `@hot` / `@bug`, which read the store. An empty
`@hot` set prints a warning and runs the whole corpus — no label clearing both
gates is information, not a reason to refuse work — while a glob that matches
nothing stops the run.

`--hot-every N` (default 5 in `make fuzz`) turns every Nth run into a hot
round: the whole budget goes to the labels that cleared the density gate,
because the weighted sampler only ever reaches them by luck. An empty hot set
falls back to the normal stream, so a healthy store still gets its sweep.

`--emit-every N` (default 0, off) asks another lane to lower the program every
Nth case without building or running it: `--emit-lanes c99,zig` names the lanes.
This is the only way an explore run can reach `<lane>:*` labels at all — those
labels are emitted by the lane, and a mode that never calls it leaves them
uncovered no matter how many cases it spends. Emit-only labels count as
front-end coverage and never as verified coverage: nothing ran, so nothing
agreed, and the report says so in its own line under the coverage table.

Deep mode pays the C build on every `--every`-th clean case (default 8) and
`--sanitize` adds ASan/UBSan to the build, which reports `sanitizer_fail` for
memory errors.  The sanitizers are opt-in per build (`_cc_build(sanitize=True)`),
not a default that every build inherits: layer 4 rebuilds the C lane at `-O2`
to ask a different question, and a LeakSanitizer exit code on the lane's known
leaks would end that comparison before it compared anything. A leak-only report is `leak_expected`, not a bug: the shared C
lane does not free its heap allocations yet, so every `Vec` or `String` it
builds leaks, and counting those would drown the real errors. `c99_build`
means the lane emitted C that does not compile, and is always a candidate. Zig
is not fuzzed: `zig build-exe` costs seconds per case, so it belongs to the
corpus tests, not to a sweep.

### Running Zig for real

Emit credit is cheap; execution is what settles a lane. `tools/zig_probe.py`
pays the build cost on a fixed sample instead of inside the sweep, so the Zig
column can say "measured on N cases" rather than "never executed":

```sh
.venv/bin/python -m tools.zig_probe --cases 24 --artifacts build/fuzz/zig-probe24
```

For each corpus index it asks `polyglot check` first, then runs the program on
the Python lane and on real Zig, and compares what both printed. `main() -> i64`
prints its value on every compiled lane, so the Python side appends that value
too; comparing bare `stdout` would read it as a Zig-only extra line. Each case
lands in exactly one bucket, and only three of them are findings:

| verdict | meaning |
| --- | --- |
| `agree` | both lanes printed the same thing |
| `front_end_rejected` | `polyglot check` refuses the program, so comparing lanes says nothing |
| `zig_refused` | the lane has no lowering for a construct; a capability gap, not a bug |
| `mismatch` / `zig_build_failed` / `zig_emit_crash` | a defect: wrong answer, Zig that does not compile, or an escaping exception |

Exit status is 1 when any of the three defect buckets is non-empty, so the tool
can gate a release the way `fuzz_triage` does. A 24-case sample reads `agree 5`,
`zig_refused 12`, `front_end_rejected 7` — half the corpus is not even a legal
program, so the honest sample size for lane comparison is the agreeing plus
refused ones. On that sample the probe found two emitter defects, both fixed: a
trailing `unreachable;` emitted after every arm already broke the label (Zig
rejects dead code as an error, not a warning), and a local that shadows an outer
one, which Zig forbids outright — the lane now refuses that with a reason
instead of emitting a program that will not build.

## The five optional backends

Everything above is one fuzzer with one generator. It has a blind spot: a
program that neither a seed nor a mutation reaches is never seen. Five
established fuzzers fill different parts of that gap, and all of them sit on the
*same* oracle — `tools/fuzz_oracles.py`, the reference lane against the Python
lane — and write their findings through the *same* writer, so
`tools/fast_fuzz.py --replay` reruns any of them.

```sh
.venv/bin/python tools/fuzz_engines.py --list          # what can run here
.venv/bin/python tools/fuzz_engines.py hypothesis --max-examples 500
.venv/bin/python tools/fuzz_engines.py hypofuzz --seconds 1800
.venv/bin/python tools/fuzz_engines.py atheris --seconds 600
.venv/bin/python tools/fuzz_engines.py grammarinator --harvest 200
.venv/bin/python tools/fuzz_engines.py schemathesis --schema openapi.yaml
```

The same dispatch is reachable from the campaign's own entry point:

```sh
.venv/bin/python tools/fast_fuzz.py --backend grammarinator --harvest 200
make fuzz-backends-list
make fuzz-backends          # the four that terminate; hypofuzz is separate
make fuzz-hypofuzz
```

| backend | the search it does | what it is good for |
|---|---|---|
| `hypothesis` | draws from a strategy, then shrinks the failure | a program nobody wrote: arithmetic over `i64`, format strings, generator draws |
| `hypofuzz` | the same properties, scheduled by coverage | long unattended runs; it decides which property to spend the next minute on |
| `atheris` | libFuzzer over *decisions*, coverage-guided | reaching combinations of mutations the campaign samples in a fixed order |
| `grammarinator` | an ANTLR grammar, generated structurally | statement shapes, harvested into `build/fuzz/corpus` so the next in-house run mutates them without `--corpus-dir` |
| `schemathesis` | OpenAPI/GraphQL schemas | an HTTP surface, if one exists; refused otherwise |

Three design decisions are worth stating, because each of them was a bug first.

**Atheris's bytes are decisions, not program text.** A random byte string is a
parse error, a parse error reaches no lane, and the coverage signal then sits
entirely inside the lexer — the first 20-second run found nothing and could not
have found anything. `decode_decisions` now reads the bytes as *which seed, and
which mutations in which order*, so every input that is generated at all parses
and exercises lowering.

**Every backend filters through `tools/fuzz_allow.json`.** The first Atheris run
reported the `defer` case — a drift that file has carried since the decision was
made — as a new bug. A second fuzzer that skips the allowlist just re-reports
the campaign's documented disagreements on every run, which trains people to
ignore the output. The rule is the same as the in-house one: kind plus feature,
with `codes` and `fingerprints` narrowing an entry, and deleting an entry brings
the drift back.

**A case that outruns its budget is a `hang`, not a bug.** `evaluate` arms a
five-second `SIGALRM`: without it a generated `while` that never moves its
counter hangs the whole property suite, which is exactly what happened. A hang
is not recorded as a disagreement — `tools/fast_fuzz.py` already owns that
verdict with a re-run on a quiet machine, and a second, weaker verdict would
produce noise nobody can defend.

The property suite is `tests/fuzz_properties/`, marked `fuzz_property`, and is
cheap enough to run on every `pytest` (25 examples per property). CI also runs
it as its own `properties` job (`pytest -q tests/fuzz_properties/`).

Atheris is the coverage-guided parser fuzzer. Its harness is
`tools/atheris_parser.py` (deliberately not `test_*.py`):

```sh
pip install atheris
python tools/atheris_parser.py -max_total_time=60
```

The Atheris wheel exists for Linux x86_64 only, so CI runs the harness in the
`fuzz-smoke` job on `ubuntu-latest`. The `fuzz-differential-smoke` job on every
pull request restores `build/fuzz/coverage.json` and `build/fuzz/cases`, replays
any saved cases, then runs a 60-second `fast_fuzz.py` batch with
`--fail-on-bugs`. The gate that turns the job red is the replay step: it re-runs
every kept case against the pull request's tree and exits 1 on `still`, which is
the only status a lead earns by being re-proved. `--fail-on-bugs` adds the rest
of that rule — a batch also fails when it rediscovers a fingerprint the campaign
page already marks `confirmed` — and never on a fresh suspect. Only a green
push to `main` saves the updated corpus, so a failed pull request cannot leave
its cases in the cache for other pull requests.

The `fuzz`
profile raises that to 500 and turns on the example database under
`build/fuzz/hypothesis-examples/`. Each property records its own case directory
when it fails, so the failure Hypothesis shrinks is the program that replays.

Nothing here is a dependency. A missing tool is a `skipped: <reason>` line and
exit status 0, `pytest` skips the property module when `hypothesis` is absent,
and `make fuzz-backends` runs whatever the machine has.

## Long runs, watching and triage

A run that is meant to outlive a terminal publishes progress itself:

```sh
.venv/bin/python tools/fuzz_driver.py --cases 1000000 --seconds 7200 \
  --workers 2 --mode deep --every 100 --sanitize \
  --state build/fuzz/c99_1m/state.json \
  --artifacts build/fuzz/c99_1m/artifacts \
  --progress build/fuzz/c99_1m/artifacts/progress.json

.venv/bin/python tools/fuzz_watch.py build/fuzz/c99_1m/artifacts/progress.json --follow
```

`progress.json` is rewritten atomically every 1,000 cases and every five
seconds; it carries the target, elapsed seconds, cases per second, ETA, the
status counts and the live fingerprint list. `fuzz_watch` only reads that file,
so it never attaches to the workers. A missing file means the first checkpoint
has not happened yet, not that the run died.

After the run, `tools/fuzz_triage.py` walks a run's `cases/` tree, re-proves
each fingerprint with the same `deep`/`sanitize` flags recorded in the
manifest, delta-debugs the source, and writes `minimized.poly` plus
`minimized_attempts`. It exits 1 when a candidate is stale or no longer
reproduces, because a reduction that cannot prove the fingerprint is worse
than no reduction:

```sh
.venv/bin/python tools/fuzz_triage.py build/fuzz/c99_1m/artifacts
make fuzz-triage FUZZ_TRIAGE_PATH=build/fuzz/c99_1m/artifacts
```

## Reading a candidate

A fingerprint is `sha1(kind|feature|slug(detail))` with digits and paths
normalised, so the same defect reached by two mutations is one line.

| kind | what it means |
| --- | --- |
| `emit_crash` / `parse_crash` | an exception escaped the lane or the parser |
| `lane_refuses` | the lane refused a program the reference ran |
| `lane_hang` | the lane did not finish; the reference did |
| `runtime_divergence` | one side raised, the other returned |
| `panic_mismatch` | both raised, and the exception classes differ |
| `reference_divergence` | the reference raised, the lane returned |
| `value_mismatch` | both finished; stdout or return value differs |
| `false_diag` | the reference refused what the lane executed |
| `unchecked_error` | the lane emitted Python that fails at run time |
| `c99_*` / `sanitizer_fail` | the C lane's share of the same questions |
| `timeout_compile` | `cc`/`zig` never returned, alone, at the lane ceiling |
| `true_infinite_loop` | the built binary never finished, alone, at the ceiling |

`lane_hang` is the one kind that is checked twice, and twice is not optional.
The per-case budget is wall clock (`STEP_SECONDS = 0.25`), and a worker the OS
descheduled past it reports a timeout with nothing looping at all. A lone lane
timeout is re-run inline with `RETRY_SECONDS = 3.0`; if that finishes, the case
goes on to the ordinary output comparison.

An inline re-run is not enough on a busy box, and the 2026-12-20 sweep is what
proved it: a 50 000-case run on two cores reported six `lane_hang` cases, and
every one of them finished in 0.16–0.20 s when re-run alone. Under eight
workers on two cores the inline retry is itself preempted, so it timed out for
the same reason the first attempt did and confirmed its own false positive. The
timeout is therefore reported as `suspect` and recorded rather than counted;
when the pool is torn down, `_confirm_hangs` re-emits each suspect and runs it
serially with `VERIFY_SECONDS = 15.0` and nothing competing for the cores. Only
that second timeout is a `lane_hang`.

The serial pass distinguishes three endings, because "not a timeout" is not the
same as "nothing to see": `timeout` stays a candidate, `raise` becomes a
`lane_crash` candidate — emitted code the host rejects is a defect of its own,
and the empty-suite defect below only surfaced after this split — and reaching
the output comparison means `timeout_cleared`.

### A timeout is a question, not a bug

Every budget in this toolchain is wall clock, so it is a property of the machine
as much as of the program. The 2026-12-29 sweep is the standing evidence: 50 000
cases on an 8 GB M1 at 8 workers reported `c99_hang=3195`, and every one of the
44 kept cases replayed as `agree_c99` — the box was at 3.4 GB of 4 GB swap and
the binary was queued behind a dozen `cc` processes. So:

* **A campaign lists suspects.** `report.md` and the summary say
  `distinct suspects: N (unconfirmed)`, and `--replay` is what turns one into a
  bug: it re-runs the kept case against this tree and exits 1 on `still`, and
  `--update-report` writes that as `confirmed` on the campaign page.
* **The CI gate reads that status, not the sweep's opinion.** `--fail-on-bugs`
  exits 1 only for a suspect the page already marks `confirmed` (or, in the
  replay step, for a case that still fails); a fresh lead never fails a merge,
  because the sweep sees one host on one afternoon and that is exactly what
  produced 3195 red runs. `--fail-on-suspects` is the strict gate for a human
  who wants every new lead to show up, and it is not meant for CI.
* **Each lane has its own clock** (`tools/fuzz_timeouts.py`): a Python lane, a
  `cc` build, a C binary, a `zig` build and a Zig binary each get a floor and a
  ceiling, because a compile that needs a second is not a program that loops.
* **The budget is dynamic.** A case's own Python-lane duration and the lane's
  moving average (`timings.json`, folded from `timings.jsonl` samples with
  `MULTIPLIER = 20`) raise the clock, floored and capped. A host that is
  uniformly slow raises its own budgets instead of reporting a hang per case.
* **Compile and run are separate verdicts.** `timeout_compile` is a compiler
  that never returned; `true_infinite_loop` is a binary that never finished.
  They are never folded into one `c99_hang`, which is what made triage
  impossible: the label said "hang" for a queue.
* **A C timeout is re-run as C**, not as Python: `_confirm_c99` re-emits,
  rebuilds and re-runs it at the lane ceiling with the pool gone, so a second
  timeout is the program.
* **Cleared timeouts say why.** `timeout_swap` when the host was paging
  (`swap_fraction() >= 0.2`) and `timeout_cleared` when it was merely busy; the
  summary prints a `note:` line when the host was paging, so the next reader
  replays instead of filing.

A `both_hang` case still spends no budget: if neither side finishes there is no
disagreement to explain. `tests/test_fast_fuzz.py` pins the cleared, the
confirmed and the crash verdict, and `tests/test_empty_suite.py` pins the
emitter bug that made the third verdict necessary.

One asymmetry is worth stating because it cost a sweep: the oracle must ask the
front end the same questions `polyglot run` asks. It used to call
`typecheck_assignment_diagnostics` alone, so a program `run` rejects with
`E003` — ``if`` used where a `bool` is required, `while if 99 > 100 { .. }` —
was still translated by the reference, which lowered the unit condition to
`int(None)` and raised `TypeError`. The lane ran the same program and returned
the right answer, and the report blamed the lane for a divergence that was the
oracle executing a program the compiler refuses. `_reference` now runs
`check_array_lengths` and `check_foundations` first and answers `refused`, which
is the only verdict that keeps "the reference refused" and "the reference
crashed" apart. Whenever a diagnostic is added to `run`, it belongs in the
oracle in the same commit.

`panic_mismatch` is the one kind that needs an argument, because two failures
are not automatically a disagreement. A candidate needs two *specific*
exception classes that differ. Agreement, and therefore `both_raise`, covers
three things: the reference's message carries a diagnostic code (`error[E003]`),
which means it rejected the program rather than crashed, so the honest status is
`reference_refused`; either side named only a wrapper (`RuntimeFailure`,
`OptionalChainMemberError`), which names no contract of its own; or the two
share a class, because within one class the message is prose and the two hosts
word it differently. `_panic_verdict` holds those three exemptions, and nine of
the first twelve `panic_mismatch` candidates were one of them.

`oracle_hole`, `both_raise`, `both_hang`, `reference_refused`, `invalid_hang`,
`leak_expected` and `expected` are statuses, not bugs. `expected` comes from
`tools/fuzz_allow.json`, which matches on kind, feature and optionally a
fingerprint — a drift with a written reason, including the known OPEN semantic
items in `NOTES.md`.

## What the first runs found

The 2026-12-13 sweep found six defects; five were fixed in the same change and
the sixth is recorded open:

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

The layered driver then found two layer-2 drifts the run comparison cannot see,
and both are the same shape: the lane executes a program the reference refuses.
It reassigns `total = total + …` on a non-`mut` binding (`vec_mut`), and it
reads `p.x` on an `Option` instead of stepping through it (`option`/`chains`).
Whether the lane owes those checks or is entitled to assume a checked AST is a
decision for the language, so they are left as candidates rather than fixed
here.

## Limits worth knowing

- The 33 `zig:*` labels stay at zero, and the earlier explanation here was
  wrong in one detail worth correcting. `--emit-lanes zig` alone does nothing:
  the emit sampling rides on `--emit-every`, which defaults to 0, so runs that
  passed only the lane name never asked zig to lower anything. With
  `--emit-every 3 --emit-lanes zig` on a 4 480-case explore, 1 494 cases asked
  the zig lane to lower the program and it answered `ok` 632 times and refused
  742 — a 50 % emit refusal rate, which is the useful number here.
- A `zig:` label reached that way is credited as *front-end* coverage and never
  as a comparison: nothing builds or runs Zig, `coverage_scope()` keeps `zig` out
  of every mode's denominator, and `_verifiable()` drops emit-only hits from the
  verified set. So the row reads 0 % because the lane is never executed, not
  because its labels are lost. Treat the zig column as *emit-credited, never
  verified*, rather than as 0 % covered.
- The Python lane is healthy against the reference: a 50 000-case sweep found
  no new defect there. The output comes from the young C lane, whose ceiling is
  ~30 cases/s, so "bugs per minute" is bounded by `cc`, not by the pool.
- A lane refusing a construct the reference supports is a capability gap, not
  a bug, until the lane claims that construct; the report separates the two.
- The C oracle compares stdout *and* the value `main` returns, because the C
  driver prints the return value itself.
- The driver executes the reference's compiled namespace directly, so a program
  that prints inside `main` is compared on those prints plus the return value.
- Mutations sometimes produce programs that are type-invalid; those land in
  `reference_refused` or `oracle_hole` and do not inflate the bug count.
- Four `c99:*` labels — `expr_while`, `expr_for`, `expr_loop`, `expr_while_let`
  — are **unreachable**, not merely uncovered, and the store will keep reporting
  them until the language changes. They fire only for a loop in value position,
  and the front end refuses that with `E003 type mismatch: expected i64, found ()`
  before any lane sees it (SPEC 10.307 records the c99 lane's matching refusal,
  which exists because the lane used to emit `void x = ({ … })` when it was
  reached by hand). No generator change can reach them: a mutation that produced
  `let x = for i in 0..3 { i };` would land in `reference_refused`, not in a
  hit. They are dead branches in the lane until `let x = loop { … }` becomes a
  legal program.
- Three more `c99:` labels — `expr_block`, `block_to_lines`, `printf_value` — are
  reachable and do fire under `--emit-lanes c99`, but `_verifiable()` excludes
  `emit_hits` from the ledger, so they never appear as verified. That exclusion
  is the report being honest about what it measured: emitting a construct is not
  the same evidence as running it, and the three would otherwise inflate the
  coverage number by three cases of "the lane printed the right C".
