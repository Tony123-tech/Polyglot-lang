# Security and readiness

This document collects, in one place, what polyglot-lang does **not** guarantee.
The specification states each of these where the feature lives; this file exists
so a downstream user can find the whole list before adopting anything.

Read this first if you are considering polyglot-lang for anything other than
study, experimentation or a personal prototype.

## Scope and threat model

What the project is: an experimental language and toolchain with a shared
front end, a Python translator and a PyO3/Rust native lane as the two tier-1
backends, plus optional c99, zig, wasm and AArch64 JIT lanes.

What it is not: a sandbox for untrusted input, a memory-safe runtime in the
Rust sense, or a production compiler with a security posture.

The threat model the project does address is **honest compilation**: the same
source either produces the same answer and the same diagnostic on every
backend, or a backend refuses the construct by name. A silent, backend-specific
difference is treated as a defect (SPEC 1.7). That is a correctness property,
not a security property.

The threat model the project does **not** address:

- an adversary who controls the source being compiled
- an adversary who controls the host process (environment, files, dynamic linker)
- side channels, timing, or resource exhaustion from compiled code
- memory corruption that the checker's approximations fail to catch

## Do not use it for these

1. Compiling or running code you did not write, without an OS-level boundary
   around it (container, seccomp, separate user, no network).
2. Anything where a wrong answer is a safety, financial or legal outcome.
3. Anything where "the borrow checker said OK" is presented as a security claim.
4. Long-lived services: the toolchain and the standard library are not
   versioned for that, and there is no package manager.

## Known incompleteness (the honest list)

### Ownership and borrowing (E009)

The checker is a **bounded NLL approximation**, not Rust's borrow checker.
Some aliasing shapes and partial-field moves are outside the analysis and are
left to the backend. A program that the checker accepts can still be rejected
by rustc, and a program it rejects can be fine. Do not read "E009 silent" as
"memory safe".

### Termination (`#[terminates]`)

The checker is conservative: it refuses legal recursive shapes. Mutual
recursion is **not implemented**, so a pair of functions that call each other
cannot be proved terminating even when they are. `#[terminates]` is a proof
obligation for the shapes it accepts, not a general termination guarantee.

### Backend width

The four optional lanes implement a subset and refuse the rest by name (E003 /
E007). Round 1 is explicit about this (SPEC 14.9, `docs/backend-matrix.md`
section 9.4): `?[i]`, seven sequence methods and a method call on a numeric
literal are python-lane only; c99, zig and wasm refuse the whole Round 1
surface. Refusal is loud, but it means a program that runs on one backend may
not compile on another.

`zig` in ReleaseFast mode makes an index out of range **undefined behaviour**;
the checked behaviour is only available in the safety-checked build modes.

### Units of measure (E017)

The check fires only when both operands carry a known unit, so a program can
combine incompatible quantities through an unannotated intermediate. A scale
difference (`m` against `km`) is reported rather than rescaled. Units are erased
before code generation, which is why they cannot change a runtime value — and
also why a unit cannot protect anything at runtime.

## Host-language leakage

The toolchain is built on Python and on PyO3/Rust.

- The Python lane wraps runtime failures as the project's own diagnostic, but a
  host exception can still surface from a code path that has not been wrapped.
  When that happens the message is a Python traceback, not a diagnostic with an
  `E0xx` code. Treat any traceback as a defect worth reporting.
- The PyO3 boundary converts `Result`/`Err` and `Option` by fixed rules, some of
  which are documented as platform-limited. A conversion that looks surprising
  at the boundary belongs in that list, not in a workaround.
- Generated Python and Rust code runs with the privileges of the process that
  compiled it. The compiler does not drop privileges, does not restrict the
  filesystem, and does not restrict network access for the code it produces.

## The sandbox is not a security boundary

`--sandbox` filters what the interpreter is allowed to reach through the
language surface. It is an application-level filter inside the same process
address space as the host. It is **not** an isolation mechanism: it does not
stop memory corruption, it does not stop a host bug, and it does not survive a
compromised dependency.

If you must run untrusted source, put the boundary outside:

- a container or VM with no host mounts
- `seccomp`/`pledge`-style syscall filtering
- a separate unprivileged user with no network
- a hard timeout and an output cap on the process

None of these are provided by this repository. In one sentence: the built-in
sandbox is not an isolation boundary.

## Hardware plan reference modules

`security/sandbox.py` exposes five declarative plans. Each plan validates its
inputs, can be serialized with `to_dict()` and rebuilt with `from_dict()`, and
re-checks its invariants with `validate()`. Each plan also answers three
questions:

- `explain()` says why real execution is refused with `E007`.
- `native_requirements()` says what a native implementation needs.
- `python_limitations()` says what pure Python cannot enforce.

Every plan has `executable == False` and a `caveat` fixed to
`REFERENCE_CAVEAT`. A plan is documentation for a future native backend, not
enforcement. The plans are:

| Plan | Python cannot enforce | What a native implementation would need |
| --- | --- | --- |
| `MprotectIsolationPlan` | Reserving memory, setting page permissions, catching guard-page faults | `mmap`/`mprotect` with page alignment, before/after guard pages and a fault handler |
| `SyscallAllowlistPlan` | Generating or loading eBPF, installing a syscall filter | A seccomp-bpf or Seatbelt compiler/loader and an architecture syscall table |
| `PkuDomainPlan` | Writing PKRU/POE registers, switching protection keys | Memory protection keys, per-thread PKRU state and WRPKRU/POE writes |
| `CfiShadowStackPlan` | Forcing a hardware shadow stack, instrumenting compiled calls | CET/shadow-stack setup and compiler-inserted call/return markers |
| `SpectreBarrierPlan` | Emitting or executing a CPU barrier instruction | Architecture-specific fence instructions and code generation at the recorded placement |

The factories (`sandbox_mprotect_heap_isolate`, `sandbox_ebpf_syscall_synthesize`,
`sandbox_pku_mpk_domain_switch`, `sandbox_cfi_shadow_stack_emit`,
`sandbox_spectre_lfence_inject`) refuse `execute=True` and output methods such
as `apply()`, `to_bpf()`, `to_seatbelt()`, `activate()`, `install()` and
`inject()` with `E007`. See `docs/security.md` for the short index.

## Optional tools and skipped tests

The suite needs cargo, zig, wasmtime and valgrind for the slow lanes. When a
tool is absent the test **skips** and the gate reports "explained by the missing
toolchain". A skip is not a pass. A green run on a machine without cargo proves
the Python lane and the shared analyses, and says nothing about the native lane.

## Snyk findings and the ignore policy

The repository keeps a `.snyk` policy file. Every finding in a Snyk scan falls
into one of three groups, and the group decides whether it is ignored or fixed:

- **Ignore, by design.** The differential fuzzer runs generated programs in a
  subprocess on purpose, and SHA-1 appears only as a non-cryptographic cache or
  fingerprint key. Neither is a credential or a security boundary.
- **Ignore, test-only.** Path Traversal and Command Injection findings under
  `tests/` come from tests that build their own temporary path or run a fixed
  command line. Before ignoring one, confirm the test does not read arbitrary
  paths or environment variables from the host.
- **Fix, product path.** `runtime/gui_presenter.py` builds the presenter with an
  argument list; it does not use `shell=True`. `backends/rust/compiler.py`
  removes only its own build seed and atomically replaces its own artifact;
  both paths are derived from the build directory and cache root, never from
  user input. Keep that property when the file changes.

`.snyk` holds only real scan ids with a reason and an expiry date. A finding
without a scan id is reported in SECURITY.md rather than hidden in the policy.

## Workflow trust

CI never uses `trigger: pull_request_target`; external pull requests run under
`pull_request` with a read-only token, so a fork cannot reach repository
secrets. Generated or downloaded artefacts are not executed by the workflow
files, and the native/wasm lanes run only the tests this repository ships.

## Threat model (current)

In scope:

- Compiler crashes or hangs on malformed `.poly` input.
- Generated Python/Rust escaping its intended seam without a diagnostic.
- Path traversal in build cache and artifact replacement.
- Command injection through tool invocations or environment values.

Out of scope:

- Running untrusted programs without an external sandbox (see above).
- Vulnerabilities in optional user-installed toolchains (cargo, zig, cc).
- Denial of service by design in the fuzzers and benchmarks.

## Snyk finding status

No reviewed finding currently has an ignore entry in `.snyk`. When a scan is
run, record each finding here with its category (fuzzer exec, non-password
SHA-1, test-only, or product fix) and the date it was triaged.

## Known unsafe usage

- Do not run `polyglot run` on untrusted files without an external sandbox.
- Do not put secrets in `.poly` source or in environment variables passed to
  the compiler; errors and telemetry may include source lines.
- Do not trust `--backend wasm` as an isolation boundary.

## Private disclosure process

1. Do not open a public issue for a suspected vulnerability.
2. Use GitHub private vulnerability reporting (Security tab) or contact the
   maintainer directly.
3. Include the source, backend, observed behaviour and reproduction steps.
4. The maintainer acknowledges within 7 days and coordinates a fix and
   disclosure date.

## Reporting

Report a suspected security issue privately to the maintainer rather than in a
public issue. A report is most useful with: the source, the backend, the
observed behaviour, and whether the process was inside any external boundary.

## Snyk status

- `.snyk` policy present.
- No real SNYK IDs recorded until reviewed findings.
- Scan unavailable without credentials/manifest.
