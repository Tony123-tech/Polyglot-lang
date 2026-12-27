# Telemetry

Polyglot does not send telemetry. The CLI does not contact the network for
normal commands. `doctor`, `run`, `check` and the backends work offline.

Session telemetry is local only: compile timings, cache hit counts,
monomorphization counts and hot-patch status are kept in memory so
`polyglot telemetry` can print them. Nothing leaves the machine, and no network
opt-in exists today. Network telemetry is therefore off by default and cannot
be enabled in this version.

Privacy rules for the local snapshot:

- Paths, project names and user names are replaced before any snapshot is
  printed or saved. Residual home and temp paths are scrubbed again.
- Source code is never recorded. Source length and function names are counts
  and labels, not program text.
- Error messages and hot-patch details are redacted for paths.
- Inspect the payload with `polyglot telemetry --json` before saving a baseline.

Disable even the local collector for one run with global
`polyglot --disable-telemetry ...` or `polyglot telemetry --disable-telemetry`,
or for the whole shell with `POLYGLOT_DISABLE_TELEMETRY=1`. While disabled,
recorded events are dropped and snapshots report `telemetry collection is
disabled`.

The only command that contacts the network on purpose is `upgrade`, which asks
the package index for the latest version. Pass `--offline` to skip that request.
It sends no project information: only the fixed PyPI package URL is requested.
