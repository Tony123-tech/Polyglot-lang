# Benchmarks

Four workloads, one command, one JSON record:

```
make bench          # writes build/reports/bench.json
```

| workload | what it measures |
| --- | --- |
| `loop_sum` | a scalar `while` loop with two mutations per iteration |
| `vec_pipeline` | building a `Vec`, then `map` + `filter` + `len` |
| `string_build` | repeated `String` concatenation (copy cost per step) |
| `group_by` | the Round 1 `group_by` sequence method over a built vector |

Every workload prints a checksum, and the checksum is recorded with the timing.
A benchmark that got faster by doing less work is worse than no benchmark, so a
change in the checksum invalidates the comparison.

## How to read it

- **Single host, single run.** The JSON carries `platform`, `machine`, `python`
  and whether `cargo` was present. Numbers from different hosts are not
  comparable and should not be quoted as one.
- **Python lane only unless cargo exists.** With cargo the runner still measures
  the Python lane; the native lane has its own parity tests, not this harness.
  The `lane` field says which host this was.
- **Median of `--repeat` samples,** with min and max kept so a noisy host is
  visible rather than averaged away.
- **Compile time is separate.** `compile_ms` is one compile of that workload;
  the run timings exclude it.

## Adding a workload

Add an entry to `WORKLOADS` in `bench/run_bench.py`: source text, a `main` that
prints one number, and nothing that depends on a wall clock. Keep the set small
and stable; a workload array that grows with every change stops being a
baseline.
