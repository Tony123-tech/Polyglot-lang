# Telemetry

Polyglot does not send telemetry. The CLI does not contact the network for
normal commands. `doctor`, `run`, `check` and the backends work offline.

If optional, opt-in telemetry is added later, it will follow these rules:

- It is off by default.
- It uses a clear environment variable or config key with the word `telemetry`.
- It prints a message once when it is enabled.
- It never sends source code, file names, arguments, or error messages.
- It has a documented way to inspect the payload before sending.

The only command that contacts the network on purpose is `upgrade`, which asks
the package index for the latest version. Pass `--offline` or skip the command
to avoid that request.
