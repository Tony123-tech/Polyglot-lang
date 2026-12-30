# Testing

## Running

```sh
pytest -q
```

## Markers

- `slow`: long-running tests.
- `integration`: network tests.

## Writing tests

- Use `test_<module>_<function>_<behavior>`.
- Add regression tests for bug fixes.

## Speed: the artifact cache and the persistent workers

Two switches exist because the suite spends most of its wall time on work it has
already done. Both are measured, not asserted: every run that uses them prints

```
artifact cache: 76 hit, 0 miss, 0 failed, 0 bypassed (hit rate 100.0%); build 0.0s, reuse 0.12s
workers: 1312 request, 1312 served, 2 spawned, 1310 reused, 0 restarted, 0 fell back, 10 verified, 0 mismatch
```

### What actually costs the time

`python -m api.cli run` on a four-line program took 0.65 s here, and cProfile
put 0.60 s of it in `build_parser`: 625 `stat` calls, one gettext lookup per
help string, on a filesystem where a `stat` costs a millisecond. The program
itself was 8 ms. So the cost was not compilation — it was *constructing the
argument parser*, paid again by every process the suite starts.

### Parser reuse (`POLYGLOT_REUSE_PARSER=1`)

`api/cli.parser_for_run()` builds the parser once and returns it on later
calls. It is safe for a reason worth stating: `prog` is the literal `"polyglot"`
rather than a value derived from `sys.argv[0]`, and `parse_args` builds a fresh
`Namespace` per call, so a reused parser answers what a fresh one answers.
`test_reuse_and_rebuild_agree_on_what_the_cli_prints` asserts that on `--help`
and on an error path, and `api/cli.parser_build_count()` makes "built once" a
number.

The flag is off by default. The test runner turns it on for the two places that
call `main()` many times: the persistent workers, and `--persistent-workers`
does it for in-process CLI tests too.

### The artifact cache (`build/cache/test_artifacts`)

`tools/test_artifacts.py` keys an artifact on

    sha256(backend, kind, flags, toolchain identity, source, extra)

`toolchain identity` is `cc --version` (C), `zig version`, or the interpreter, so
a rebuilt compiler at the same path is a different producer — the failure mode
a path-keyed cache cannot see. The source text is in the key, not the source
path, because two tests write the same path with different text.

Rules the cache keeps:

- **A hit is validated, not assumed.** `meta.json` says `ok`, the artifact is
  there, and its size matches the recorded size (a truncated write is a rebuild).
- **A failure is recorded and never reused.** `failed.json` holds the error for
  a human; the next attempt runs the producer again, because the reason may have
  been transient.
- **`--no-cache` (or `POLYGLOT_NO_CACHE=1`) bypasses everything** and counts the
  bypasses, so a suspected hit can be reproduced for real.
- **Writes are atomic**: the build happens in `<key>.partial/` and is renamed, so
  a reader racing a writer sees the finished entry or nothing.

The c99 backend is the first consumer: under the test runner its shared object
goes through this cache instead of `~/.cache/polyglot-c99`, which adds the
compiler *version* to the key and puts the hit in the run's counters. Its
`POLYGLOT_TEST_CACHE_DIR` is unset for a library user, so nothing changes for
anyone outside the suite.

Inspect or clear it:

```sh
.venv/bin/python -m tools.test_artifacts --report
.venv/bin/python -m tools.test_artifacts --purge
```

### Persistent workers (`--persistent-workers`)

`tools/test_workers.py` keeps one worker process per backend alive and feeds it
cases over a pipe:

```
{"id": 7, "args": ["run", "case.poly", "--backend", "python"], "cwd": "...",
 "env": {"POLYGLOT_LANG": "zh-Hant"}}
{"id": 7, "ok": true, "returncode": 0, "stdout": "5\n5\n", "stderr": ""}
```

The protocol has its own descriptor (`PR_SET_PDEATHSIG` so an interrupted
session leaves no orphans). Each case is wrapped by a guard that restores, in
order: the environment, the working directory, `sys.argv`, `sys.path`, the
stdout/stderr objects, the warnings filters, the modules the case imported, and
the CLI's own module-level mutables (`api.cli._DIAG_LANG` — otherwise one
`--lang` case colours its neighbour). `gc.collect()` runs between cases.

Output written straight to file descriptor 1 is captured per case into a
temporary file, not a pipe: the native lane prints through fd 1 from Rust, and
a version that only redirected `sys.stdout` answered `'0\n'` where a spawn
answered `'2 6\n0\n'`. That is a real regression the verification caught, and
it is why raw descriptor output is concatenated before the captured stream.

**The old path is the default and the fallback.** A call is served only when it
is this repo's CLI, with `capture_output` (or `check`), text, no `stdin`/
`input`, no `timeout`, no `shell`, no explicit `stdout`/`stderr`, and this
interpreter. Everything else — a different module, a pipe the caller owns, a
binary capture, a wall-clock timeout, a worker that died — returns `None` from
the client and the caller spawns as before. `--worker-verify N` (default 5) runs
the first N cases of every worker *both* ways and compares returncode, stdout
and stderr; a mismatch retires that worker for the session and prints both
answers, so one surprise costs a slow session instead of a wrong result.

### Measuring it

```sh
.venv/bin/python tools/bench_suite.py                 # fixed sample, both modes
.venv/bin/python tools/bench_suite.py --no-toolchains # Python lane only
.venv/bin/python tools/bench_suite.py --full          # whole fast lane
```

`--no-toolchains` hides cargo and zig from the sample's `PATH`: with them
present a sample of parity tests is dominated by compiler builds, which these
switches do not address, and the comparison stops meaning anything.

### What these switches do not do

- They do not change any assertion. The same tests, the same expected outputs;
  the only difference is which process ran the CLI.
- They do not make a first run fast. A cold cache builds everything; the first
  run is the slow one by construction.
- They do not cover the slow lane's cost. A cargo build per native test is not
  a spawn problem; the native backend's own incremental cache handles it.
- A Rust extension that `abort()`s takes the worker down with it. The client
  reports the request as unserved and the caller spawns, so the case still runs;
  the cost is one worker restart, not a wrong answer.

### Numbers, from a 2-core / 4 GB VM

Three separate levers, measured one at a time. They are not additive; each
covers a different slice.

| lever | what was run | before | after |
|---|---|---|---|
| artifact cache (C99) | `tests/test_c99_backend.py`, 130 tests | 11.15 s, 74 misses | 1.72 s, 76 hits (6.5x) |
| persistent workers | 20 identical `api.cli run` calls | 25.75 s | 1.45 s (17.8x) |
| pytest basetemp off the repo mount | one Zig link test | 43.4 s | 3.4 s (12.8x) |

The worker number is the shape of the win, not the shape of this suite. The
whole repo has **83 `subprocess.run(... "-m", "api.cli")` call sites across 64
test modules**, and most tests call the compiler in-process. A spawn-heavy
sample (`tests/test_bytecode_phase*.py`, `tests/test_f1_cli.py`) moves from
47.3 s to 37.0 s (1.28x) with `--persistent-workers` — real, but small, because
there are only a handful of spawns per test to remove. The cache is the lever
that matters for compile-heavy modules, and the filesystem is the lever that
matters for everything that links a binary.

### The filesystem is the third lever

`/home/user` here is a host-mapped filesystem (`hpvs_fs`), `/tmp` is a local
disk. Linking an executable onto the repo mount costs **tens of seconds** on
this VM:

```
zig build-exe ... -femit-bin=/tmp/out           2.8 s
zig build-exe ... -femit-bin=build/probe/out   46.6 s
```

So a test that writes its binary under the pytest basetemp pays that per link.
The same test, same code, with `--basetemp` under `/tmp`: **43.4 s → 3.4 s**.
On a normal laptop this delta is invisible; here it is the largest single reason
the suite is slow. `tools/bench_suite.py` therefore defaults its basetemps to
`/tmp/polyglot-bench` (`--basetemp-root`).

What this means for daily use: if a run is going to build or link anything,
`--basetemp=/tmp/...` buys more than either switch. The cache directory itself
is fine on the repo mount — a hit only reads the artifact, it does not link it.
