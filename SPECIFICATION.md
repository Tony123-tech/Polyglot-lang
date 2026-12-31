# polyglot-lang Specification v0.5.0

## 0. Conventions

The key words MUST, MUST NOT, SHOULD, SHOULD NOT, and MAY in this document are to be interpreted as described in RFC 2119.

A requirement is marked Normative when it applies to both backends without platform-specific variation. A requirement is marked Platform-defined when Section 8 defines backend-specific behaviour. A requirement is marked Deferred when it is out of scope for the current version and tracked separately.

An entry number is an identifier, not an ordinal. An entry that has shipped never moves, because `NOTES.md`, `CHANGELOG.md`, the tests and the code cite it by number; a later addition takes the next free number in its group, so Section 10 reads in the order the work landed rather than in numeric order. `python -m tools.spec_order --check` refuses a number written twice and a sentence that names the wrong title version.

## 1. Positioning

- **1.1** polyglot-lang MUST be defined as a programming language, not as a Python extension.
- **1.2** The language MUST provide two backends: a Python transpilation backend and a Rust backend that emits PyO3 extension modules.
- **1.3** Language semantics MUST be defined by this specification and MUST NOT be defined by backend implementation details.
- **1.4** The language MUST be definable independently of Python. The Python backend is one execution mode of the language.
- **1.5** An official embedding API MAY be provided. Such an API MUST NOT alter core language semantics.
- **1.6** Every platform difference MUST be listed in Section 8. Silent platform differences are prohibited.
- **1.7** A single source file MUST be accepted by both backends unless it uses a feature marked Platform-defined in Section 8. Platform-defined features MUST produce an explicit error or a documented backend-specific result. They MUST NOT silently produce differing behaviour.

**Acceptance criteria**

- Each Platform-defined feature has a test asserting either an explicit error or the documented result.
- No platform difference exists outside Section 8.

## 2. Type System

- **2.1** The primitive types `i64`, `f64`, `bool`, and `String` MUST be available in both backends. Normative.
- **2.2** The container types `Vec<T>`, `Option<T>`, and `Result<T, E>` MUST be available in both backends. Normative.
- **2.3** The composite types `struct`, `enum`, and `impl` MUST be available in both backends. Normative.
- **2.4** `usize` and `isize` MUST be distinct types from `i64`. Normative.
  - **2.4.1** The native backend MUST map `usize` and `isize` to the corresponding Rust types.
  - **2.4.2** The Python backend MUST represent `usize` and `isize` as `int` and MUST validate the target range at every `as` boundary.
  - **2.4.3** `Vec::len()` MUST return `usize`. In the Python backend, the returned `int` MUST represent `usize`, and values outside the target range MUST raise `OverflowError` at the point of conversion, not at the point of return.
  - **2.4.4** Indexing MUST accept `usize`. An `i64` index MUST require an explicit `as usize` conversion.
  - **2.4.5 (Retired in v0.2.5).** The transitional permission to represent `usize` and `isize` as `i64` or to insert automatic boundary casts is retired. Implementations MUST follow 2.4.1–2.4.4.
  - **2.4.6** No implicit conversion exists between `usize`/`isize` and `i64`. A value of one type MUST NOT be assigned, passed, or returned where the other is expected. An explicit `as` conversion is required at every boundary.
  - **2.4.7** A type error caused by 2.4.6 MUST report:
    - (a) the source type,
    - (b) the expected type,
    - (c) the location of the boundary,
    - (d) a suggested fix using `as`,
    - (e) a warning that `as` may wrap or truncate the value.

    The suggestion and warning MUST use one format for every boundary. The compiler MUST NOT classify boundaries as safe or unsafe. Errors MUST include a stable error code. When a character span is available, the location line MUST include ` (span S..E)`. With a span, the diagnostic uses a six-line format; without a span, the five-line format is used.

  - **2.4.8** The Python backend MUST represent `usize` and `isize` as `int` and MUST NOT raise on a value that is within the target's `usize`/`isize` range.
  - **2.4.9** An `OverflowError` MUST be raised only at an explicit `as` boundary (per 2.4.6), when the value does not fit the target type. `len()` and other `usize`-returning operations MUST NOT raise on their own.
  - **2.4.10** `usize` and `isize` are platform-dependent in width. The width MUST be determined by the compilation target, not by the machine running the compiler.
  - **2.4.11** When the native backend is cross-compiled to a target whose pointer width differs from the host, the Python backend MUST simulate the target's pointer width for `usize` and `isize` operations.
  - **2.4.12** Simulation under 2.4.11 MUST:
    - (a) reject values outside the target's `usize`/`isize` range with `OverflowError` at an explicit `as` boundary,
    - (b) preserve the target width in all arithmetic that depends on `usize`/`isize`,
    - (c) be selectable by the user so that host-width behaviour remains available.
  - **2.4.13** A program that depends on a specific `usize` width MUST declare it explicitly (mechanism deferred to a later version).
  - **2.4.14** A `for` loop variable takes the element type produced by the iterator. A range over `usize` yields `usize`; a range over `i64` yields `i64`. No implicit conversion is inserted.
  - **2.4.15** The c99 and zig lanes MUST enforce the 2.4.2 boundary the same way: a value that
    does not fit the target `usize`/`isize` range at an explicit `as` MUST be refused at run
    time with `value <v> does not fit in usize (target width 64-bit)` and a non-zero exit,
    rather than wrapped by the host cast. Every other integer cast follows 2.5 and wraps.
  - **2.4.16** The scalar conversions `int()` and `float()` MUST NOT take an `Option` or a
    `Result`. A wrapper holds a number only after it is unwrapped, so `int(maybe)` is a
    diagnostic, not a conversion: it MUST be reported as `E003` before any backend runs the
    program, with a hint to `unwrap()`, use `?`, or `match` on the value first. The refusal
    MUST be the same for `check` and `run`, and MUST NOT depend on a lane: a lane that
    carried the wrapper through, or a reference that raised a host `TypeError` for it, is a
    defect in the front end, not a difference between backends.
  - **2.4.17** `int()` and `float()` MUST also accept a `str`, parsed the way the reference
    parses it: surrounding whitespace is ignored, at least one digit is required, and any
    text after the number is refused. A string that is not a number MUST fail at run time
    with the reference's own sentence (`invalid literal for int() with base 10: '<text>'`
    or `could not convert string to float: '<text>'`) and a non-zero exit, on every lane
    that runs the program. The lanes carry i64 / f64 range, so a number wider than the
    lane's type is refused rather than wrapped.
  - **2.4.18** `int()` and `float()` MUST also refuse every value that has no numeric reading:
    a container (`Vec`, array, `VecDeque`, map, set), a tuple, a struct, an enum, a function,
    and unit (`()`). The rule is a whitelist, not a blacklist: the argument MUST resolve to a
    numeric type, `bool`, `String`, or `str`, and anything else is `E003` before a lane runs,
    naming the type it saw. A type variable left unresolved by inference is not evidence of a
    misuse, so `fn g<T>(x: T) { int(x) }` MUST stay legal.
  - **2.4.19** A condition slot (`if`, `while`, `guard`) MUST refuse a value that is not a
    `bool`, including unit: a block with no tail expression, a call to a function declared
    without a return type and without a tail expression, and a binding initialised from
    either. The diagnostic is `E003` from `check`, so no lane is asked to lower the program.
  - **2.4.20** The `?.` operator MUST refuse a subject that is not an `Option`, including a
    `String` value or literal: `s?.len()` on a `String` is `E014`, not a chain. A subject whose
    type inference left unknown stays unjudged, but every subject whose type the front end
    knows MUST be checked.
  - **2.4.21** A value whose type does not match the boundary it crosses MUST be refused with
    `E001` from both `check` and `run`, before any lane lowers the program. A fuzz case that
    hits this rule MUST be classified as a front-end refusal, never as a divergence: the
    shared lane being laxer than the reference at a boundary is not a disagreement about a
    legal program.

- **2.5** The additional integer types `i8`, `i16`, `i32`, `u8`, `u16`, `u32`, `u64`, `i128`, and `u128` MUST be supported. The implicit-conversion rules of 2.4.6 and the diagnostic requirements of 2.4.7 apply to all integer types (including `usize`, `isize`, and `i64`). Explicit `as` conversions between integer types MUST follow Rust semantics for truncation, wrapping, and sign interpretation. The Python backend enforces integer cast boundaries as documented in 8.1.
- **2.6** Integer overflow behaviour MUST be documented per backend in Section 8.1. Cross-backend parity is not required.
- **2.7** The `as` conversion MUST follow Rust semantics in the native backend. Its Python backend behaviour MUST be documented in Section 8 until the type system work is complete. Deferred.
- **2.8** Termination checking is opt-in through `#[terminates]`.
  - **2.8.1** A function annotated `#[terminates]` MUST be proven to terminate. Compilation MUST fail if the proof fails.
  - **2.8.2** Functions without `#[terminates]` are not checked.
  - **2.8.3** The checker MUST accept bounded `for` loops, `while` loops with
    a strictly decreasing variant that has a lower bound, self-recursive calls
    that each strictly decrease at least one argument under a lower-bound
    guard, and recursive cycles with a common decreasing measure (10.99). A
    call from an annotated function to another function whose own
    `#[terminates]` proof already succeeded is accepted; a call to an unproven
    or unannotated function is rejected as outside the proof subset.
  - **2.8.4** The checker is sound but incomplete. It MUST NOT accept a non-terminating function annotated `#[terminates]`.
  - **2.8.5** Termination failure MUST use the five-item format of 2.4.7, adapted as in the termination error format.

**Acceptance criteria**

- Tests cover parsing and preserving the attribute, each accepted proof pattern, each required rejection, parity of backend diagnostics, and the unannotated opt-out.

**Acceptance criteria**

- A parity test exists for every Normative type requirement.
- Negative-index and out-of-range tests exist for the Python backend.
- Every Deferred requirement has an entry in Section 10.
- A test exists for 2.4.6 (no implicit conversion between `usize`/`isize` and `i64`; an explicit `as` is required at every boundary).
- A test exists for 2.4.7 (a type error caused by 2.4.6 reports the source type, the expected type, the boundary location, a suggested `as` fix, and a warning that `as` may wrap or truncate).
- A test exists for 2.4.10 (the width of `usize` and `isize` is determined by the compilation target, not the host).
- A test exists for 2.4.11 and 2.4.12 (cross-compilation simulation rejects out-of-range values, preserves the target width, and can be disabled to fall back to host width).
- A test exists for 2.4.14 (range loop variables retain the range element type without implicit conversions).
- A test exists for 2.4.16 (`int()`/`float()` of an `Option` or `Result` is an `E003` in both `check` and `run`, and the fuzz funnel counts the program as refused rather than as a divergence).
- A test exists for 2.4.18 (`int()`/`float()` of a `Vec`, a struct, a tuple and unit are `E003` in both `check` and `run`, and a generic `int(x)` over `T` stays legal).
- A test exists for 2.4.19 (`if nothing()` and `if c` where `c = { 1; }` are `E003` from `check`, and the lane is never asked).
- A test exists for 2.4.20 (`s?.len()` and `"ell"?.contains(..)` on a `String` are `E014`).
- A test exists for 2.4.21 (`v.len()` returned from an `i64` function is `E001` in both `check` and `run`, and the fuzz funnel counts the program as refused rather than as a `reference_divergence`).
- A test exists for 2.4.17 (`int("42")`, `int("  -7  ")`, `float("3.75")` and `float("2.5e2")` agree across the reference, c99 and zig, and a non-numeric string fails with the same first line and exit status on all three).

- **2.9** A failure detected while a program runs MUST be reported as a located diagnostic, not as an exception raised by the host language the backend is written in.
  - **2.9.1** The guarded operations are integer `/` and `%` with a zero divisor, out-of-bounds indexing of `Vec`, arrays, and slices on the Python backend, out-of-bounds assignment through an index (`v[i] = x`, including compound assignment) on the Python backend, and `panic!`, `assert!`, `assert_eq!`, and `assert_ne!` on both backends. The native backend does not emit a located guard for index assignment; Rust's own bounds check still panics. The Zig backend cannot guard indexing: a `&[T]` parameter lowers to a many-item pointer `[*]T` with no length, and the release build disables Zig's own safety check, so an out-of-range read is undefined behaviour (10.54).
  - **2.9.2** A guarded failure MUST carry a public diagnostic code, the line and column of the failing expression or macro call, and a fix hint. Runtime failures reuse `E002` ("semantic proof or termination obligation") because a guard that fails at run time means the obligation the compiler assumed could not be discharged; the public guarded-failure code set is `E001`–`E009`, where `E009` is the ownership diagnostic of 8.16 (2.4.7). `E009` is not part of the original pillar surface: before 11.26 it named an out-of-range cast literal, and that case was moved to `E008` when ownership took the code over, so a log written before 11.26 that mentions `E009` refers to the older meaning.
  - **2.9.3** A guarded failure MUST NOT surface the host exception's class name or message. `ZeroDivisionError`, `IndexError`, `AssertionError`, and `RuntimeError` MUST NOT appear in the diagnostic a program failure produces.
  - **2.9.4** The Python backend MUST raise a `RuntimeFailure` carrying `code`, `line`, `col`, and `help_text`. Its CLI rendering is the five-line format of 2.4.7 with `error[E002]: <message>`, `note: runtime failure`, and `at: line N, column M`.
  - **2.9.5** The Zig backend MUST print the same first line and the same `at: line N, column M` line to standard error and then terminate with a non-zero status. Because that exit tears down the process hosting the CLI, the Zig failure path is reported by those two lines rather than by the CLI's own formatter.
  - **2.9.6** Float division by zero MUST NOT fail: the Python backend follows IEEE 754 (`x / 0` yields a signed infinity, `0 / 0` yields NaN), matching Rust's float semantics. Only integer division and remainder by zero are guarded.

- **2.10** An `if` or `match` branch is block-valued. It MAY contain zero or more statements followed by an optional tail expression. When a tail expression is present it is the branch value; when it is absent the branch value is `()`. The single-expression restriction is retired, and no backend may reject a branch for containing statements.
  - **2.10.1** A block-valued branch MUST yield its tail value in value position (a `let` initialiser, a `return` operand, an argument, or a function tail), not `()` and not the host's missing-value sentinel.
  - **2.10.2** The Python backend has no block expression, so a branch that carries statements MUST be lowered as statements that assign the branch value to a temporary, which the enclosing form then reads. The branch value MUST NOT be discarded.

**Acceptance criteria**

- `tests/test_runtime_failures.py` covers each guarded operation, the carried code and position, the CLI five-line rendering, and cross-backend agreement on the first and last line.

## 3. Mutability

- **3.1** Variables MUST be immutable by default.
- **3.2** `let mut` MUST declare a mutable binding.
- **3.3** Function parameters MUST preserve the mutability intent of the source. Generated code MUST reflect that intent.
- **3.4** The compiler MUST NOT change the declared mutability of a binding. Generated native code MAY include `#![allow(unused_mut)]`.

**Acceptance criteria**

- A parity test exists for each mutability rule.
- Generated native code preserves the declared mutability intent; this is verified by an explicit mutability-preservation test.

## 4. Pattern Matching

- **4.1** The parser MUST support the following pattern forms: or-patterns, literal ranges, tuple patterns, struct patterns, `@` bindings, reference patterns, slice patterns, rest patterns, const patterns, path patterns, and macro patterns.
  - **4.1.1** Const patterns lower to the corresponding constant path in both backends. Macro patterns are parsed for tooling but rejected with the shared `E007` diagnostic in both backends; neither backend emits an arbitrary macro token stream. See 10.16 and 8.23.4.
  - **4.1.2** All other forms listed in 4.1 MUST be supported by both backends.
- **4.2** Match exhaustiveness MUST produce a diagnostic for a known `Option` or `Result` scrutinee that is missing a `None` or `Err` arm. Exhaustiveness analysis for other types is Deferred.
  - **4.2.1** The diagnostic MUST include the scrutinee type and the missing variant(s).
  - **4.2.2** The diagnostic severity is Platform-defined: it is a translation-time warning in the Python backend and a compile-time error in the native backend. See 8.9.
  - **4.2.3** A guarded match arm (`pattern if cond`) is never exhaustive on its own, even when its pattern is irrefutable: a match whose arms are all guarded (or whose only covering arm carries a guard) MUST be treated as non-exhaustive unless an unguarded fallback arm exists. A no-match at runtime raises the lane's standard non-exhaustive-match failure (`RuntimeError` in the reference backend, a compile error in native Rust, a trailing `@panic("no match")` in Zig, `WasmUnsupportedError` diagnostic in the experimental WASM lane). The C99 lane refuses a non-exhaustive `match` at code generation with `C99UnsupportedError("non-exhaustive `match`")` rather than emitting a runtime failure, because its match lowering requires a static fallback arm.
- **4.3** Duplicate bindings and inconsistent bindings across or-pattern alternatives MUST be rejected with a source location.
- **4.4** Box patterns MUST follow Section 8.3.
- **4.5** Payload enum slices MUST follow Section 8.4.
- **4.6** A standalone `..` pattern MUST be rejected by the parser.

**Acceptance criteria**

- A numbered test exists for each supported pattern form.
- Each rejection rule has a test asserting the documented error class and source location.
- An exhaustiveness-diagnostic test asserts that the diagnostic names the scrutinee type and the missing variant(s), for both backends.

## 5. Error Handling

- **5.1** `Option<T>` and `Result<T, E>` MUST be available in both backends.
- **5.2** The `?` operator MUST have consistent propagation semantics across backends for synchronous functions. See Section 8.5.1. The concrete `Err` representation follows Section 8.5.2.
  - **5.2.1** `?` applied to a value whose type is neither `Option<T>` nor `Result<T, E>` MUST be rejected before translation with a diagnostic that names the offending type and says to match the value instead. Unknown or opaque operand types MUST NOT trigger this diagnostic.
- **5.3** The behaviour of `?` inside an async function is Platform-defined. See Section 8.5.3.
- **5.4** `if let` MUST be supported for the builtin `Some`, `None`, `Ok`, and `Err` patterns in both statement and expression positions (including `let` initialisers and call arguments). Other if-let pattern forms MUST raise a translation error until they are implemented.
  - **5.4.1** When a builtin carrier pattern is matched against a scrutinee whose known type is not that carrier, the compiler MUST name both the pattern’s carrier and the scrutinee type (`Some` needs `Option`, `Ok`/`Err` need `Result`). A user-defined enum that declares the same variant name MUST be exempt.
- **5.5** The concrete representation of `Err` is Platform-defined. See Section 8.5.2.
- **5.6** Native `Result::and_then` and `Result::or_else` MUST be supported. Their continuations operate on the native `PyErr` error representation described in 8.5.4.
- **5.7** Method dispatch MUST be type-aware. `Option` and `Result` receivers—including `Some`/`None`/`Ok`/`Err` expressions, annotated bindings, `pop`/`next` results, and free calls whose declared return type is `Option` or `Result`—MUST lower `map` to the matching combinator. `Vec` receivers MUST retain collection semantics. See 7.2.1, 7.2.3, and 7.2.4.
- **5.8** The following combinators are Platform-defined:
  - **5.8.1** `Result::is_ok`, `Result::is_err`, and `Result::map_err`. See Section 8.5.5.
  - **5.8.2** `Option::ok_or` and `Option::ok_or_else`. See Section 8.5.6.
- **5.9** `let PATTERN = EXPR else { DIVERGE };` MUST be supported in both backends for a refutable pattern. The else block MUST diverge; the Python backend appends a located failure if it does not, and the native backend relies on Rust's diverging-block requirement. See 8.23.1.

**Acceptance criteria**

- A parity test exists for synchronous `?`.
- `tests/test_language_diagnostics.py` pins the `?`, `if let`, and `while let` carrier diagnostics and the container index message.
- The async behaviour of `?` is documented in Section 8.5.3.
- A parity test exists for type-aware `Option::map`, `Result::map`, and `Vec::map` dispatch.
- Each combinator marked Platform-defined or Unsupported has an entry in Section 10.
- A Platform-defined test exists for each of `Result::is_ok`, `Result::is_err`, `Result::map_err`, `Option::ok_or`, and `Option::ok_or_else`.

## 6. Async

- **6.1** Async MUST be marked Experimental and MUST NOT be part of the normative core of this specification. See Section 8.2.1.
  - **6.1.1** Full async support is a planned core feature. Until it is specified, async remains Experimental and does not satisfy the independence requirement of 1.4. Moving async into the core MUST be recorded as a SPEC version increase (see 11.1) and MUST precede any async parity test (see 11.3).
- **6.2** The async execution model is Platform-defined. See Section 8.2.2.
- **6.3** The native future type MUST be documented as Send-aware: a future whose captured values are Send MUST be usable across threads. See Section 8.2.3.
- **6.4** Async free functions MUST be supported in both backends. The native backend MUST use the language's own future type. Async `impl` methods with `&self` or `&mut self` receivers MUST be supported; by-value receivers are Deferred. For `&mut self`, the native backend MUST use an atomic borrow guard, copy mutable fields before the future runs, and commit field writes only when the future completes successfully; overlapping calls MUST be rejected.
  - **6.4.1** Async free functions in the Python backend MUST execute synchronously until the async execution model is moved out of Experimental.
- **6.5** `while let PATTERN = EXPR { ... }` MUST be supported in both backends for refutable patterns over an `Option`-returning expression such as `pop` or `next`. The scrutinee MUST be re-evaluated on every iteration and the body MUST run only when the pattern matches. See 8.23.1.
  - **6.5.1** A builtin carrier pattern in `while let` MUST obey the same carrier diagnostic as 5.4.1.

**Acceptance criteria**

- A native async free-function test exists.
- An async embedding test exists.
- A native async `&self` impl-method test exists.
- A native async `&mut self` impl-method test verifies the borrow guard and commit-on-success lowering.
- A Python async free-function test asserts synchronous execution. This test asserts backend-specific behaviour and is not a parity test; see 11.3.1.
- Each Deferred item is recorded in Section 10.

## 7. Standard Library Boundaries

- **7.1** The standard library MUST be divided into three layers:
  - core: `Vec`, `String`, `Option`, and `Result`. Normative.
  - collections: `HashMap`. Normative.
  - platform-specific: the async executor and payload enums. See Section 8.
- **7.2** Each library function MUST be marked Normative, Platform-defined, or Deferred. The complete function table is given in Sections 7.2.1 through 7.2.8.
- **7.3** A function marked Platform-defined MUST have an entry in Section 10.
- **7.4** `HashMap` MUST be classified as a collections-layer type, not a core type.

**Acceptance criteria**

- A table of standard library functions with status markers exists.
- No Platform-defined function lacks a Section 10 entry.

### 7.2.1 `Vec<T>` (core)

| Function                                          | Status    | Reference                                                            |
| ------------------------------------------------- | --------- | -------------------------------------------------------------------- |
| `push`, `pop`, `len`                              | Normative | 2.4.3                                                                |
| index `v[i]`                                      | Normative | requires `usize` per 2.4.4                                           |
| `contains`                                        | Normative | —                                                                    |
| `sort`, `sort_by`                                 | Normative | —                                                                    |
| `map`, `filter`, `fold`                           | Normative | type-aware dispatch per 5.7                                          |
| slice `&v[a..b]`                                  | Normative | —                                                                    |
| `extend`                                          | Normative | —                                                                    |
| `insert`, `remove`, `retain`, `dedup`             | Normative | —                                                                    |
| `windows`, `chunks`                               | Normative | —                                                                    |
| `is_empty`, `clear`, `reverse`                    | Normative | —                                                                    |
| `first`, `last`, `get`                            | Normative | —                                                                    |
| `truncate`                                        | Normative | —                                                                    |
| `sort_unstable`                                   | Normative | —                                                                    |
| `rotate_left`, `rotate_right`, `fill`, `swap`     | Normative | out-of-range behaviour per 8.8                                       |
| `extend_from_slice`, `resize`, `split_off`        | Normative | —                                                                    |
| `partition`, `sort_by_key`, `is_sorted`           | Normative | —                                                                    |
| `drain`, `extract_if`, `resize_with`, `fill_with` | Normative | 8.23.10; `extract_if` accepts a predicate or a range and a predicate |
| `sort_unstable_by`, `partition_point`             | Normative | numeric comparator convention in 8.23.10                             |
| `binary_search_by`, `binary_search_by_key`        | Normative | returns `Result<usize, usize>`                                       |
| `swap_with_slice`                                 | Normative | equal-length slices only                                             |
| `vec![...]` macro                                 | Normative | lowered to the shared array AST; both forms below                    |
| `vec![a, b, ...]` / `vec![value; count]`          | Normative | `vec![value; count]` requires a `usize` count                        |

### 7.2.2 `String` (core)

| Function                                                                   | Status                                         | Reference                        |
| -------------------------------------------------------------------------- | ---------------------------------------------- | -------------------------------- |
| `len` (UTF-8 bytes), `chars`, `bytes`                                      | Normative                                      | —                                |
| `split`, `join`                                                            | Normative                                      | —                                |
| `replace`, `trim`, `starts_with`, `ends_with`                              | Normative                                      | —                                |
| `to_uppercase`, `to_lowercase`                                             | Normative                                      | —                                |
| `parse::<T>`                                                               | Normative; failure behaviour Platform-defined  | 8.7                              |
| slice `&s[a..b]` (UTF-8 byte offsets)                                      | Normative                                      | 8.8                              |
| `==`, `<` and other comparisons                                            | Normative                                      | —                                |
| `+` concatenation                                                          | Normative                                      | —                                |
| `repeat`                                                                   | Normative                                      | negative-count behaviour per 8.8 |
| `find`                                                                     | Normative                                      | —                                |
| `is_empty`                                                                 | Normative                                      | —                                |
| `trim_start`, `trim_end`, `is_ascii`                                       | Normative                                      | —                                |
| `lines`, `split_whitespace`                                                | Normative                                      | —                                |
| `as_bytes`, `is_char_boundary`, `to_ascii_lowercase`, `to_ascii_uppercase` | Normative                                      | —                                |
| `rfind`, `strip_prefix`, `strip_suffix`, `split_once`, `rsplit_once`       | Normative                                      | —                                |
| `replace_range`, `insert`, `insert_str`, `remove`, `truncate`              | Normative; Python mutators rebind the value    | 8.23.10                          |
| `split_at`, `split_off`, `retain`                                          | Normative                                      | 8.23.10                          |
| `match_indices`, `rmatch_indices`, `split_inclusive`, `rsplit_inclusive`   | Normative; iterators are materialized as lists | 8.23.10                          |
| `String::from(...)`                                                        | Normative                                      | —                                |

### 7.2.3 `Option<T>` (core)

| Function                                    | Status                                           | Reference                   |
| ------------------------------------------- | ------------------------------------------------ | --------------------------- |
| construction `Some`, `None`                 | Normative                                        | —                           |
| `is_some`, `is_none`, `unwrap`, `unwrap_or` | Normative                                        | —                           |
| `unwrap_or_else`                            | Normative; the fallback closure is lazy          | —                           |
| `and_then`, `or_else`, `filter`             | Normative; native uses Rust standard combinators | type-aware dispatch per 5.7 |
| `map`                                       | Normative                                        | type-aware dispatch per 5.7 |
| `ok_or`, `ok_or_else`                       | Platform-defined                                 | 5.8.2, 8.5.6                |

### 7.2.4 `Result<T, E>` (core)

| Function                       | Status                                           | Reference                   |
| ------------------------------ | ------------------------------------------------ | --------------------------- |
| construction `Ok`, `Err`       | Normative                                        | —                           |
| `?` operator, synchronous      | Normative; `Err` representation Platform-defined | 5.2, 5.5, 8.5.1–8.5.2       |
| `?` operator, asynchronous     | Platform-defined                                 | 5.3, 8.5.3                  |
| `is_ok`, `is_err`, `map_err`   | Platform-defined                                 | 5.8.1, 8.5.5                |
| `map`                          | Normative                                        | type-aware dispatch per 5.7 |
| `unwrap_or_else`               | Normative; the fallback closure is lazy          | —                           |
| `ok`, `err`                    | Normative                                        | —                           |
| `and_then`, `or_else` (native) | Normative; native errors use `PyErr`             | 5.6, 8.5.4                  |
| `and_then`, `or_else` (Python) | Normative                                        | —                           |

### 7.2.5 Platform-defined function behaviour

Every row MUST have an entry in Section 8 and a cross-reference in Section 10.

| Behaviour                                 | Reference          |
| ----------------------------------------- | ------------------ |
| Integer overflow                          | 8.1                |
| `as` conversion, Python backend           | 2.7 (Deferred)     |
| `parse` failure behaviour                 | 8.7                |
| Async execution model                     | 8.2 (Experimental) |
| `Err` concrete representation             | 8.5.2              |
| `Result::is_ok`, `is_err`, `map_err`      | 8.5.5              |
| `Option::ok_or`, `ok_or_else`             | 8.5.6              |
| Box patterns                              | 8.3                |
| Payload enum slices                       | 8.4                |
| `usize` / `isize` boundary                | 2.4.1–2.4.4, 8.6   |
| `HashMap::get_mut` Python-boundary result | 8.10.2             |
| Numeric and index boundary errors         | 8.8                |
| Non-exhaustive match diagnostic           | 8.9                |
| `std:fs` host seam and `Err` payload      | 8.11               |

### 7.2.6 Collections and platform-specific types

| Type                        | Status                                              | Reference       |
| --------------------------- | --------------------------------------------------- | --------------- |
| `HashMap`                   | Normative                                           | 7.1, 7.4, 7.2.7 |
| `BTreeMap`                  | Normative (M3)                                      | 7.2.8, 10.25    |
| `HashSet`                   | Normative (M3)                                      | 7.2.8, 10.25    |
| Async executor (`PyFuture`) | Platform-defined                                    | 8.2.2–8.2.3     |
| Payload enum exposure       | Platform-defined (native: internal; Python: public) | 8.4.2           |

`HashMap<K, V>` supports `K` in `{i64, String}` and `V` in `{i64, String, bool, f64, Vec<i64>, HashMap<K2, V2>}` where `K2`/`V2` are themselves in the supported sets (depth 1). `BTreeMap<K, V>` supports `K` in `{i64, String}` and `V` in `{i64, String, bool, f64, Vec<i64>}`. `HashSet<T>` supports `T` in `{i64, String}`. Deeper nesting is Deferred. See 10.25.

### 7.2.7 `HashMap<K, V>` (collections)

| Function                                                                                      | Status                                                   | Reference     |
| --------------------------------------------------------------------------------------------- | -------------------------------------------------------- | ------------- |
| `new`, `insert`, `get`, `remove`, `contains_key`, `len`, `is_empty`, `keys`, `values`, `iter` | Normative (N8)                                           | 7.2.6, 8.10.1 |
| `entry(k).or_insert(v)`                                                                       | Normative (N8 minimal entry subset)                      | —             |
| `entry(k).insert(v)`                                                                          | Normative; native uses explicit occupied/vacant lowering | 8.23.10       |
| `get_mut`                                                                                     | Platform-defined at the Python boundary                  | 8.10.2        |
| `entry(k).or_insert_with(f)`                                                                  | Normative (M3)                                           | 7.2.6         |
| `entry(k).and_modify(f)`                                                                      | Normative (M3)                                           | 7.2.6         |
| `entry(k).or_insert_with_key(f)`                                                              | Normative (M3)                                           | 7.2.6         |
| `entry(k).or_default()`                                                                       | Normative                                                | 7.2.6         |

### 7.2.8 `BTreeMap<K, V>` and `HashSet<T>` (collections)

| Function                                                                                                         | Status                                  | Reference |
| ---------------------------------------------------------------------------------------------------------------- | --------------------------------------- | --------- |
| `BTreeMap::new`, `insert`, `get`, `remove`, `contains_key`, `len`, `is_empty`, `keys`, `values`, `iter`, `entry` | Normative (M3)                          | 7.2.6     |
| `BTreeMap::get_mut`                                                                                              | Platform-defined at the Python boundary | 8.10.2    |
| `BTreeMap::first_key_value`, `pop_first`, `range` (exclusive and inclusive)                                      | Normative                               | 8.23.10   |
| `HashSet::new`, `insert`, `contains`, `remove`, `len`, `is_empty`, `iter`                                        | Normative (M3)                          | 7.2.6     |
| `HashSet::get_mut`                                                                                               | Platform-defined at the Python boundary | 8.10.2    |
| `HashSet::is_subset`                                                                                             | Normative                               | 8.23.10   |

### 7.2.9 Basic builtin surface

The language does not expose Python's free builtin namespace as a second set of untyped globals. Basic operations are provided by typed module functions exported through `std:prelude`, by methods, or by language syntax:

| Operation | Surface and decision |
| --- | --- |
| `abs`, `min`, `max`, `clamp` | `std:math` provides `abs_i64`, `abs_f64`, `min_i64`, `max_i64`, `clamp_i64`, `min_f64`, `max_f64`, `clamp_f64`, all available through `std:prelude`. `std::cmp::max` and `std::cmp::min` are the two-value comparison forms and MUST agree on the reference, C99 and native backends (8.24.8). Free-standing `abs`, `min`, `max` and `clamp` are not added. |
| `sum`, `sorted`, `reversed` | `std:algo` provides `sum`, `sort`, `reverse_values` and `is_sorted` through `std:prelude`. `std:iter` provides iterator consumers and stays opt-in. Free-standing `sorted` and `reversed` are not added; use `sort` or `reverse_values` and the receiver methods. |
| `any`, `all`, `map`, `filter`, `enumerate`, `zip` | No free Python function is added. Adapter and predicate methods follow the method surface; typed iterator helpers in `std:iter` stay module-only. |
| `round` | The receiver method `.round()` is the supported spelling on the reference, native and C99 backends; no free `round` is added. |
| `len`, `range`, `str`, `int`, `float`, `bool` | `len` is a method; `range` is Rust range syntax in loop and slice positions; `str` uses `fmt::to_string` or format strings; `int` and `float` use the conversion rules of 2.4.16-2.4.17; no free `bool` alias is added. |
| `type_of`, `type_name` | Intentionally unsupported: the language has no runtime type-reflection model and this specification does not define one. Calls remain `E003` unknown function. |
| `print` | `print` and `println!` remain the global output builtins (8.27). |

`std:iter` and `std:num` stay opt-in and are not included by `std:prelude`. Flat `include!` name resolution has no overload disambiguation, so adding `std:iter` would shadow `std:algo::sum` (and duplicate `abs_i64`, `count_even` and `sum_squares`), changing a call such as `sum(vec![...])` from a `Vec` to an `Iterator`; `std:num` only forwards to `std:math`, which is already in the prelude. `input()` and `open()` are outside this surface because they need separate host and I/O semantics.

The reference Python backend and shared Python lane can still accept an undeclared Python builtin when the front end does not type it; this is a pre-existing reference-lane divergence, not part of the language surface. Other lanes MUST refuse an unsupported name with the existing unknown-function or unsupported-construct diagnostic rather than inventing Python-only behaviour.

**Acceptance criteria**

- `tests/test_stdlib_builtins.py` covers prelude availability, numeric cases, empty collections, ordering, rounding and clamping boundaries, iterator/enumerate/zip cases, and a cross-lane `std::cmp` golden case.
- Native `std::cmp::max` and `std::cmp::min` lower to comparisons and agree with the reference and C99 backends.

## 8. Platform Differences

This section defines the platform differences permitted by this specification. Each difference MUST have a test asserting the documented behaviour.

### 8.1 Integer overflow and integer casts

- **8.1.1** Integer overflow behaviour is Platform-defined. Native fixed-width integer overflow follows Rust semantics (panic in debug builds; wrap in release builds unless overflow checks are enabled). Python integers remain arbitrary precision.
  - **8.1.1.1** Native tests MUST assert wrap or panic behaviour according to build/profile where covered.
- **8.1.2** Cross-backend numerical results MAY differ when overflow occurs.
- **8.1.3** Explicit `as` conversions between integer types MUST follow Rust semantics natively. In the Python backend, fixed-width integer `as` casts apply Rust-like wrapping/truncation/sign interpretation unless the source is a literal integer value outside the target range, in which case `OverflowError` is raised at the `as` boundary. `usize`/`isize` casts remain range-checked per 2.4.9 and 2.4.12. See 2.5 and 10.26.
- **8.1.4** This difference MUST be recorded in Section 10.
- **8.1.5** Float-to-integer `as` casts truncate toward zero in both backends. NaN and infinities become 0. Native Rust saturates at the target type's bounds; the Python backend wraps the truncated value to the target width. The difference MUST be recorded in Section 10. See 10.28.
- **8.1.6** `char as i64` yields the Unicode scalar value in both backends. Integer-to-`char` casts are limited by Rust in the native backend: only `u8 as char` is accepted, and wider integer sources are rejected at Rust compile time. The Python backend accepts any integer in `0..=0x10FFFF` except the surrogate range `0xD800..=0xDFFF`, and raises `ValueError` otherwise. See 10.29.
- **8.1.7** `bool as i64` yields `0` or `1` in both backends. `i64 as bool` is a truthiness conversion in the Python backend (`0` is false, any non-zero value is true); the native backend rejects it at Rust compile time because Rust has no `integer as bool` cast. See 10.30.

**Acceptance criteria**

- Native overflow/cast tests exist where covered by the test suite.
- Python overflow/cast and boundary tests exist where covered by the test suite.

### 8.2 Async execution

- **8.2.1** Async MUST be marked Experimental.
- **8.2.2** The execution model is Platform-defined. The native backend drives futures on a single-threaded reactor thread backed by `mio`. Each task has a waker that enqueues it for polling; timer deadlines and Unix file-descriptor readability are delivered by the same reactor. When Python awaits a pending native future, `PyFutureIterator` yields an `asyncio` future created on the running loop, and the reactor completes it thread-safely with `loop.call_soon_threadsafe`. The native runtime also provides internal `polyglot_sleep_ms` and Unix-only `polyglot_readable` helpers; these are runtime helpers, not language-level standard-library functions. The internal `await_with_timeout` helper waits for a reactor wakeup or its deadline with the GIL released, rather than busy-polling, and raises `PyTimeoutError` on expiry. The Python backend executes async functions synchronously until a later version specifies otherwise.
- **8.2.3** The native future type MUST be Send when its captured values are Send. Cross-thread await MUST be supported for such futures. If a captured value is not Send, the native backend MUST reject the generated Rust at compile time.

**Acceptance criteria**

- A native async test exists.
- A cross-thread await test exists for Send captures.
- A native timer test demonstrates reactor wakeups without busy-polling.

### 8.3 Box patterns

- **8.3.1** Box patterns MUST be supported only by the Python backend until stable Rust supports them.
- **8.3.2** The native backend MUST reject Box patterns with an explicit error before invoking the Rust compiler.
  - **8.3.2.1** The error MUST identify the Box pattern's source location.

**Acceptance criteria**

- A Python Box pattern test exists.
- A native rejection test exists in `tests/test_native_n2a_patterns.py`.

### 8.4 Payload enum slices

- **8.4.1** Payload enum slices MUST be supported by both backends. The frame that a slice pattern needs is a slice, not the `Vec` a variant carries, so the native backend lowers the pattern to a nested match over `payload.as_slice()` rather than changing the enum representation.
- **8.4.2** Native payload enums MUST remain internal and MUST NOT be exposed as Python classes.
- **8.4.3** The native lowering MUST handle one slice pattern plus a wildcard fallback. The slice may be the whole payload, one argument of a payload that also carries sibling fields, a struct field, or one element of a nested `Vec<Vec<T>>`; a rest segment (`[first, .., last]`) MUST be part of the same length test. A second slice pattern, a guard on the slice arm, or a missing wildcard fallback MUST be refused with `E007` naming the pattern, because a nested match cannot fall back to an outer arm.

**Acceptance criteria**

- A Python payload slice test exists, and it asserts a hit, a wrong-length miss, an empty variant and a nested `Vec<Vec<i64>>` payload.
- A native payload slice test exists and asserts the same hit and miss shapes.
- A native refusal test exists for a second slice arm.

### 8.5 Result representation

- **8.5.1** `?` propagation MUST be consistent across backends for synchronous functions.
- **8.5.2** The concrete `Err` representation is Platform-defined: the native backend uses `PyErr`; the Python backend uses its runtime `Result` object.
  - **8.5.2.1** The Python backend `Result<T, E>` MUST be a class with `Ok(value)` and `Err(error)` constructors.
- **8.5.3** The behaviour of `?` inside async functions is Platform-defined.
- **8.5.4** Native `Result::and_then` and `Result::or_else` use Rust's standard combinators over `Result<T, PyErr>`. A continuation receives the `PyErr` on the error path and MUST return a `Result<_, PyErr>`.
- **8.5.5** `Result::is_ok`, `Result::is_err`, and `Result::map_err` are Platform-defined.
  - **8.5.5.1** The Python backend MUST support them on its runtime `Result` class.
  - **8.5.5.2** The native backend MUST support them via `PyErr`.
- **8.5.6** `Option::ok_or` and `Option::ok_or_else` are Platform-defined.
  - **8.5.6.1** The Python backend MUST support them on its runtime `Option` class.
  - **8.5.6.2** The native backend MUST support them where the `Err` type can be inferred; otherwise it MUST raise `RustCompileError`.

**Acceptance criteria**

- A synchronous `?` parity test exists.
- The async `?` behaviour is documented.
- Each deferred combinator is listed in Section 10.
- A Platform-defined test exists for each of `Result::is_ok`, `Result::is_err`, `Result::map_err`, `Option::ok_or`, and `Option::ok_or_else`.

### 8.6 `usize` and `isize` boundary

- **8.6.1** `usize` and `isize` MUST be distinct language types.
- **8.6.2** The Python backend MUST represent them as `int` and MUST validate the target range at the boundary.
- **8.6.3** Out-of-range values MUST raise `OverflowError`.

**Acceptance criteria**

- A parity test exists for `Vec::len()`.
- Range-validation tests exist for the Python backend.

### 8.7 String parsing failure

- **8.7.1** Native `parse::<i64>()` uses Rust's typed parse and MUST surface a parse failure as a `RustCompileError` at compile time when the input is statically known to be invalid, or as a runtime error otherwise.
- **8.7.2** Python `parse::<i64>()` lowers to `int()` and MUST raise `ValueError` on invalid input.
- **8.7.3** Successful parsing produces the same numeric result in both backends.
- **8.7.4** This difference MUST be recorded in Section 10.

**Acceptance criteria**

- A native test asserts the documented failure behaviour.
- A Python test asserts `ValueError` on invalid input.
- A parity test asserts identical successful results.

### 8.8 Numeric and index boundary errors

- **8.8.1** `String::repeat` with a negative count MUST raise an explicit error in both backends. Native MAY rely on Rust's behaviour; the Python backend MUST raise `ValueError`.
- **8.8.2** `Vec::rotate_left` and `Vec::rotate_right` with an out-of-range count MUST raise an explicit error in the Python backend and MUST follow Rust's panic behaviour natively.
- **8.8.3** `Vec::swap` with an out-of-range index MUST raise an explicit error in the Python backend and MUST follow Rust's panic behaviour natively.
- **8.8.4** String slicing at a non-UTF-8 boundary MUST raise in both backends; it MUST NOT silently change indexing semantics.
- **8.8.5** These differences MUST be recorded in Section 10.

**Acceptance criteria**

- A native test exists for each boundary case.
- A Python test exists for each boundary case.
- A parity test asserts that both backends raise rather than silently differing.

### 8.9 Non-exhaustive match diagnostic

- **8.9.1** A match expression that does not cover all possible values of a known `Option` or `Result` scrutinee MUST produce the diagnostic required by 4.2.
- **8.9.2** The native backend MUST follow Rust's compile-time exhaustiveness check. A non-exhaustive match in native source MUST be a `RustCompileError`, not a warning.
- **8.9.3** The Python backend MUST emit a translation-time warning and MUST raise `RuntimeError` when a non-exhaustive match falls through at runtime.
- **8.9.4** This difference MUST be recorded in Section 10.

**Acceptance criteria**

- A native test asserts `RustCompileError` on non-exhaustive `Option` / `Result`.
- A Python test asserts a warning at translation time and a `RuntimeError` at runtime on non-exhaustive `Option` / `Result`.

### 8.10 HashMap Python boundary

- **8.10.1** The native backend MUST convert supported `HashMap<K, V>` arguments from Python dictionaries and return values to Python dictionaries. Native `Option<V>` results from `get` and `remove` convert to the corresponding value or `None`. The Python backend uses dictionaries internally and returns its runtime `Option` object from `get` and `remove`.
- **8.10.2** The Python backend's `get_mut` returns an `Option` containing a mutable view of the map entry. At a native Python boundary, `get_mut` returns an owned copy in `Option<V>`: a Rust mutable reference cannot outlive the by-value map argument. Mutating the returned copy does not mutate the original Python dictionary. Internal native use of `get_mut` remains mutable.

**Acceptance criteria**

- Tests cover the supported key/value types, operations, dictionary conversion, `usize` length boundaries, and iteration in both backends.
- Python `get_mut` returns a mutable view; native `get_mut` returns a copied value at the Python boundary.

### 8.11 `std:fs` host seam

- **8.11.1** The `std:fs` module MUST be a pure `.poly` wrapper over a small compiler-reserved host seam: `__fs_read_text(path)`, `__fs_write_text(path, contents)`, `__fs_append_text(path, contents)`, `__fs_exists(path)`, and `__fs_remove(path)`. Reads and writes return `Result<String, String>` or `Result<(), String>`; `exists` returns `bool`. Malformed host calls MUST raise a span-aware `E003` in both backends.
- **8.11.2** Host-seam calls MUST be gated by backend trust. They are available to the Python backend only when it is constructed with `trusted=True` and to the native backend only in its trusted compile path. Untrusted programs MUST NOT be able to reach the filesystem through `std:fs`.
- **8.11.3** In the Python backend an `Err` payload from `std:fs` is a raw `String`. In the native backend the language-level `Result<T, String>` is internally represented as `Result<T, PyErr>`; the payload is surfaced as a `PyErr` rather than a language string. Programs that need portable behaviour MUST match on `Err(_)` and MUST NOT propagate the payload into a language string.

**Acceptance criteria**

- A cross-backend parity test performs write/read/append/exists/remove round-trips through `std:fs` and asserts identical results.
- A test asserts `E003` with a character span for each host-seam arity violation in both backends.

### 8.12 Zig execution mode (experimental)

- **8.12.1** The Zig backend is an optional execution mode selected by `--backend zig` on `run`, `build`, `exec`, and `compile`, or by `get_backend("zig")`. It is not one of the two mandatory backends in 1.2, is not part of the Python/native parity contract, and MUST NOT be used to weaken a requirement that applies to those backends.
- **8.12.2** The Zig backend MUST require a `zig` executable on `PATH`. It generates Zig source from the shared AST, builds a dynamic library with `zig build-lib -dynamic -O ReleaseFast`, and loads the exported `__cabi_*` symbols with `ctypes`. The generated source and library MUST be cached under `~/.cache/polyglot-zig` in a directory keyed by a hash of the generated source; a cache hit MUST skip the Zig build.
- **8.12.3** The Zig build artifact is a C-ABI shared library, not a PyO3 extension module. It exposes one `export fn __cabi_<name>` wrapper per top-level function. `polyglot build --backend zig` copies the cached library next to the source. The copied artifact MUST NOT be presented as importable with Python's `import` statement.
- **8.12.4** At the `__cabi_*` boundary, integer parameters and results MUST be represented as 64-bit values (`u64` for unsigned Zig types, `i64` otherwise). Zig-native values wider than 64 bits MUST be truncated when converted at that boundary. Floating-point and pointer parameters are passed through as `f32`/`f64` and pointers; `void` results are supported.
- **8.12.5** The binary operators `+|`, `-|`, and `*|` MUST perform saturating addition, subtraction, and multiplication, clamping at the minimum or maximum value of the declared integer type instead of wrapping. They are Zig-only extensions and are not part of the portable integer contract in 2.5.
- **8.12.6** The type names `uN` and `iN` for an integer literal `N` with `0 <= N <= 65535` MUST be accepted as arbitrary bit-width integer types. Values MUST be represented at the declared Zig width. Widths above 64 bits remain subject to the truncating C-ABI rule in 8.12.4. The Python fallback lowering in `zig/lowering.py` rewrites the saturating operators to `_zig_sat_add`, `_zig_sat_sub`, and `_zig_sat_mul` and clamps at `i64` bounds; that fallback is not bit-width aware.
- **8.12.7** A `#[parallel]` annotation on a free function MUST split a direct range `for` loop in that function body into chunks executed by up to 16 worker threads, further capped by the available CPU count. Only the annotated function's direct range loop is parallelized; nested loops run serially. The implementation MUST NOT be read as providing iteration ordering, reduction, locking, or any other synchronization guarantee. A program is responsible for ensuring that parallel iterations do not race.
- **8.12.8** The type form `SimdN<T>` MUST map to Zig's `@Vector(N, T)`. The builtins `Simd::splat`, `Simd::load`, `Simd::store`, `Simd::reduce_add`, `Simd::reduce_mul`, `Simd::reduce_min`, `Simd::reduce_max`, `Simd::reduce_and`, `Simd::reduce_or`, and `Simd::reduce_xor` MUST lower to the corresponding Zig vector operations (`@splat`, slice-sourced vectors, and `@reduce`). Masking, gather/scatter, and general vector type inference are outside this execution mode.
- **8.12.9** The Zig execution mode lowers a scalar-and-container subset: free functions, scalar parameters and returns, `let`, assignment, `while`, `loop`, `break`/`continue` (including labeled-block `break <value>`), direct range and `Vec` `for` loops, `return`, integer casts, indexing (unchecked; see 8.12.12 and 10.54), binary operations, signed `/` and `%` lowered to `@divTrunc`/`@rem`, saturating operations, arbitrary-width integers, `#[parallel]` range loops, `Result<T, PillarError>` lowered to `PillarError!T`, the SIMD builtins, user-function calls, `if`/`else`, `match` over `Option`, `Result`, `Vec` length/shape patterns (8.12.27) and enums, struct declarations, construction and field access, `Vec<T>` (8.12.24), enums with payloads (8.12.25), `String` equality, ordering and concatenation (8.12.26), generic functions (8.12.28), capture-free closures (8.12.29), `Box<dyn Trait>` (8.12.30), the Zig intrinsics in 8.12.15–8.12.23, and `#[packed]` structs. `Option` is lowered only as `?T` and `Result` only as `PillarError!T`; a program outside this subset is outside the Zig contract and MAY fail to compile or produce behaviour that is not covered by this specification.
- **8.12.10** A change to this section MUST follow the versioning rule in 11.1 and MUST record the resulting boundary in Section 10.
- **8.12.11** Signed integer division and remainder MUST lower to `@divTrunc` and `@rem` respectively (truncate toward zero, matching C semantics). Unsigned division and remainder use the ordinary `/` and `%` operators.
- **8.12.12** Slice indexing `items[i]` lowers to Zig's native slice access. A `&[T]` parameter lowers to a many-item pointer `[*]T`, which carries no length and therefore no check; the library build uses `-O ReleaseFast`, which also disables Zig's own bounds check, so an out-of-range read is undefined behaviour instead of a reported failure. Reading `.len` on a many-item pointer MUST emit a `@compileError` directing the caller to pass the length explicitly as a separate `usize` argument and compare it before indexing. The Python backend does report out-of-bounds indexing as a located failure (2.9); this asymmetry is recorded in 10.54.
- **8.12.13** `Result<T, PillarError>` MUST lower to the typed error union `PillarError!T` (not `anyerror!T`). `Err(E00n)`, `Err(n)` for `1 <= n <= 8`, and `Err(error.E00n)` MUST all resolve to the corresponding `PillarError` member.
- **8.12.14** A labeled block expression (`blk: { break :blk <value>; }`) MUST use an untyped label. A type annotation belongs on the variable being assigned (`const v: T = blk: { ... }`), not on the label itself; `blk: T { ... }` is rejected by Zig when the block is an if-branch.
- **8.12.15** The counting and rearrangement intrinsics `popcount!`, `clz!`, `ctz!`, `bswap!`, and `bitreverse!` MUST accept one fixed-width integer operand and lower to `@popCount`, `@clz`, `@ctz`, `@byteSwap`, and `@bitReverse`. The operand width MUST come from the declared polyglot type, with an unannotated identifier treated as `i64` and `usize`/`isize` modelled as 64-bit. `popcount!`, `clz!`, and `ctz!` MUST yield `i64`; `bswap!` and `bitreverse!` MUST yield the operand's own type so that a 64-bit result is not truncated. A float or otherwise widthless operand MUST be rejected with `E001`, a `bswap!` operand whose width is not a multiple of 8 bits MUST be rejected with `E001`, and a wrong argument count MUST be rejected with `E003`. These intrinsics are Zig-only and are not part of the portable integer contract in 2.5.
- **8.12.16** The attribute `#[packed]` on a struct declaration MUST lower that struct to a Zig `packed struct` with the declared field order and no padding. Every field MUST have a known bit width; integers (including arbitrary widths from 8.12.6) and `bool` qualify, while floats, pointers, slices, strings, and tuples MUST be rejected with `E001` because this backend does not assign them a bit layout. `#[packed]` on a generic struct MUST be rejected with `E003`. The declared field bit widths MUST sum to the reported `bitsizeof!` result.
- **8.12.17** `bitcast!(value, T)` MUST lower to `@bitCast` through an emitted helper that carries the explicit result type, and MUST require the source and target bit counts to be equal. A width or type mismatch, a pointer or slice source, and a type name with no known width MUST be rejected with `E001` before any Zig build runs. `bitsizeof!(T)` and `sizeof!(T)` MUST lower to `@bitSizeOf` and `@sizeOf` and MUST yield `i64`; a type name that does not resolve to a known type MUST be rejected with `E001`.
- **8.12.18** The attribute `#[unchecked]` on a free function MUST emit `@setRuntimeSafety(false);` as the first statement of that function body and MUST NOT affect any other function in the module. Indexing already has no emitted bounds guard (8.12.12), so `#[unchecked]` changes arithmetic only. This attribute changes arithmetic behaviour from trapping to wrapping for that body and is Zig-only.
- **8.12.19** `add_with_overflow!(a, b)` and `mul_with_overflow!(a, b)` MUST lower to `@addWithOverflow`/`@mulWithOverflow` and yield `i64`: `1` when the operation overflowed the operand type, `0` otherwise. `wrapping_add!(a, b)` and `wrapping_mul!(a, b)` MUST lower to the same builtins and yield the wrapped value in the operand's own type. Both operands MUST have the same integer type; a float operand, a `bool` operand, an unknown width, and a type mismatch MUST be rejected with `E001`, and a wrong argument count MUST be rejected with `E003`. The builtin's `.{ value, flag }` tuple MUST be indexed directly, because struct construction is outside this backend's subset (8.12.9).
- **8.12.20** `rotl!(x, n)` and `rotr!(x, n)` MUST lower to `std.math.rotl`/`std.math.rotr` with the operand type as the comptime type argument, and MUST yield the operand's own type so the rotation stays inside the declared width. The count MUST be an integer and MUST be converted to the operand type; a count outside `0 .. width-1` traps on the conversion rather than rotating silently. A float operand MUST be rejected with `E001` and a wrong argument count with `E003`.
- **8.12.21** `int_from_float!(x)` MUST lower to `@intFromFloat` and yield `i64`, truncating toward zero; `float_from_int!(x)` MUST lower to `@floatFromInt` and yield `f64`. Each MUST reject the other operand family with `E001`: `int_from_float!` needs a float, `float_from_int!` needs an integer. An out-of-range `int_from_float!` or an integer too wide for an exact `f64` is the caller's responsibility and is recorded as a boundary in 10.53.
- **8.12.22** `alignof!(T)` MUST lower to `@alignOf` and yield `i64`. It MUST accept the same operands as `sizeof!` (8.12.17): builtin integer and float types, arbitrary-width integers, and declared structs. For a `#[packed]` struct the reported alignment is that of the backing integer, which is why `alignof!(Flags)` and `sizeof!(Flags)` agree for a 9-bit layout.
- **8.12.23** `memcpy_bytes!(dst, src, count)` MUST lower to `@memcpy` over `dst[0..count]` and `src[0..count]`, and `memset_bytes!(dst, value, count)` to `@memset` over `dst[0..count]`. The destination MUST be a pointer or slice (`E001` otherwise), the source of `memcpy_bytes!` likewise, the count MUST be an integer, and a wrong argument count MUST be rejected with `E003`. Equal lengths are guaranteed by construction (both views use the same `count`), but the regions MUST NOT overlap; `@memcpy` treats an overlap as an assertion failure.

- **8.12.24** `Vec<T>` MUST lower to a value type `PolyVec(T)` holding a length, a capacity and an allocator-backed buffer, with the structural methods `push`, `pop`, `at`, `set`, `insert`, `remove`, `swap`, `rotateLeft`, `rotateRight`, `sortAsc`, `sortDesc`, `clear`, `truncate`, `first`, `last`, `items`, `itemsMut`, `contains`, `extendFrom`, `count`, `deinit` as its members. Indexing MUST lower to `at`, indexed assignment to `set`, `for` iteration to `items`, and `.len` to `count()` yielding `i64`. `pop`, `first` and `last` MUST yield `?T`. A local `Vec` binding MUST be released with `defer <name>.deinit()` only when a pessimistic scan proves it does not escape the function; a binding that is moved out (returned, pushed into another vector, stored in a struct or passed by value) MUST NOT be released locally, because the receiver then owns the buffer. Indexing MUST NOT be bounds-checked, for the same reason as 8.12.12 (10.54).
- **8.12.25** An enum variant with a payload of more than one field MUST lower to a named struct variant `<Enum>__<Variant>` with fields `f0..fN`, because Zig requires named fields in a union payload. The variant constructor MUST therefore be emitted as `Enum{ .Variant = Enum__Variant{ .f0 = ..., .f1 = ... } }`. A `match` arm MUST bind the payload with `=> |x|` for a single field and MUST rebind each name from the named struct for a multi-field payload. A `switch` over an exhaustive enum MUST NOT receive an `else` prong; Zig rejects one as unreachable.
- **8.12.26** `String` comparison MUST lower to `std.mem.eql` for `==`/`!=` and to `std.mem.lessThan` for `<`, `<=`, `>`, `>=`, and `+` MUST lower to `std.mem.concat` over the two byte slices with the module allocator and a panic on allocation failure. A `String` result of a binary expression MUST be inferred as `String` so the emitted `const` carries a slice type rather than `comptime_int`.
- **8.12.27** A `match` whose arms are slice patterns over a `Vec<T>` subject MUST lower to a chain of element-count checks (`count() == N`, or `>= N` when the pattern ends in `..`) instead of a `switch`, because a runtime-length buffer has no switch prong. Element bindings MUST read from the vector by index. Both a whole-pattern slice and a slice pattern whose subject is a `Vec` element or a `Vec<Vec<T>>` element are supported; a guard MAY accompany the arm and is appended to the count check.
- **8.12.28** A call to a generic function MUST pass the type arguments inferred from the argument positions of the call site (for example `id(i64, 5)`); a type that cannot be inferred (`anytype`, a `void` argument, no argument at that position) MUST leave the parameter un-instantiated rather than guess.
- **8.12.29** A capture-free closure MUST lift to a generated top-level function `__poly_closure_N`, and the binding MUST hold that function as a function pointer, so a call through the variable works unchanged. A closure that reads a binding from the enclosing scope MUST be rejected with `E008` naming the captured variable: Zig has no closure type, and emitting the body without the captured state would silently change the program's meaning. A block-bodied closure MUST be emitted as its own function body. See 10.147.
- **8.12.30** `Box<dyn Trait>` MUST lower to a `Dyn<Trait>` struct holding a `*anyopaque` value pointer and a pointer to a vtable generated per (trait, concrete type). The vtable MUST carry one slot per trait method, whose signature is taken from the first impl of that trait, and each slot MUST be a generated shim that casts the opaque pointer back to the concrete type and calls the impl function. Impl methods MUST be emitted with owner-qualified names (`<Type>_<method>`) so two impls of the same trait do not collide at module scope. `Box::new(StructLiteral)` behind a `Dyn<Trait>` annotation MUST allocate with the module allocator, store the value and take the address of the (trait, concrete type) vtable. A `Box::new` whose argument is not a struct literal, and a concrete type with no impl of that trait, MUST be rejected with `E008`. Boxed trait objects are not freed by scope exit in this backend. See 10.148.

**Acceptance criteria**

- `tests/test_zig_backend.py` covers saturating `+|`/`-|`/`*|`, `u8` and `u24` arithmetic, the Python fallback lowering, a `#[parallel]` range loop, SIMD vector arithmetic and reductions, signed `/`/`%` lowering to `_zig_div`/`_zig_rem` (`@divTrunc`/`@rem`), labeled-block `break <value>`, `Result<T, PillarError>` → `PillarError!T`, `Err(E00n)` resolution, and the CLI `run`/`build` paths.
- The Zig tests are skipped when `zig` is not installed; the Python and native suites do not depend on the Zig toolchain.
- `examples/zig_parallel_simd.poly` combines `#[parallel]`, `Simd4<f64>`, `Simd::load`/`store`/`reduce_add`, and a saturating `u8` return.

### 8.13 Gleam-inspired statics (experimental)

- **8.13.1** `compiler/gleam_style/` is a pure-Python analysis layer that models Gleam-style total algebraic data types (ADTs), exhaustive pattern matching, bit-array pattern matching, and cross-target capability contracts. It is not part of the Python/native parity contract and MUST NOT be used to weaken a requirement that applies to those backends.
- **8.13.2** `gleam_enforce_total_adt_and_exhaustiveness` MUST validate that every variant of an ADT is covered by a `match`'s patterns. A non-exhaustive match MUST raise `E002` with a concrete missing-pattern witness per uncovered variant (for example `Some(Int)` or `None`), not a generic message. A wildcard pattern makes the match trivially exhaustive. Unknown variants in a pattern MUST raise `E001`.
- **8.13.3** Recursive ADTs (for example a `Tree<T>` whose `Node` variant references `Tree<T>`) MUST be resolved by a bounded Hindley-Milner-style walk. Cycles MUST be recorded; exceeding the resolution budget MUST raise `E002` rather than recurse without bound.
- **8.13.4** `gleam_lower_bit_array_pattern_matching` MUST parse patterns of the form `<<name:WIDTH[:TYPE][:ENDIAN]>>` with `TYPE` in `{binary, bit_string, utf8_codepoint, int, float}` and `ENDIAN` in `{big, little, native}`. A segment without an explicit width MUST be variable-width and MUST be the final segment; at most one variable-width segment is allowed.
- **8.13.5** Bit-array matching MUST bounds-validate every read against `len(data)` before extraction. A short buffer, a non-byte-aligned fixed segment, or a fixed width that is not a multiple of 8 bits MUST raise `E001`. No `ctypes.cast`, no `struct.unpack_from` without a length guard, and no raw pointer arithmetic is permitted. The total fixed width MUST be capped at 4096 bits.
- **8.13.6** `gleam_emit_cross_target_contracts` MUST keep pure functional data transformations portable across the Python, Rust/PyO3, Zig, BEAM, and JS target descriptors. A target that lacks a required capability MUST raise `E007` naming the missing capabilities; a `TargetDescriptor` MAY override or disable capabilities for a specific deployment.
- **8.13.7** A change to this section MUST follow the versioning rule in 11.1 and MUST record the resulting boundary in Section 10.

**Acceptance criteria**

- `tests/test_gleam_style.py` covers exhaustive and non-exhaustive matches with concrete witnesses, wildcard handling, unknown/duplicate/empty ADTs, registry errors, recursive cycle detection and budget exhaustion, bit-array parsing and matching across endian and bounds cases, and cross-target contracts with overrides and disabled capabilities.

### 8.14 Mojo-inspired systems bridge (experimental)

- **8.14.1** `compiler/mojo_bridge/` is a pure-Python analysis layer that models Mojo-style value/origin lifetimes, contiguous buffer layouts with SIMD lane analysis, MLIR capability probing, and CPython interop. It is not part of the Python/native parity contract and MUST NOT be used to weaken a requirement that applies to those backends.
- **8.14.2** `mojo_model_value_and_origin_semantics` MUST track, per binding, a value kind in `{Copyable, Movable, BorrowOnly}` and an origin in `{Owned, Borrowed, UnsafeAnyOrigin}`. Using a moved binding MUST raise `E002`. Returning a `Borrowed` binding as owned MUST raise `E001`. Declaring or returning an `UnsafeAnyOrigin` binding without the explicit `#[unsafe_origin]` opt-in MUST raise `E007`; the widening MUST never be silent.
- **8.14.3** `mojo_lower_vectorized_kernels_and_layout` MUST describe contiguous tensor/buffer layouts (shape, dtype, strides, memory order) with `is_contiguous()` and `simd_lanes()` helpers, and MUST lower simple loop kernels into a backend-neutral plan recording loop bounds, vectorizability, lane count, and an optional MLIR-style pass list. Non-contiguous layouts and layouts too small for SIMD MUST be marked non-vectorizable with a concrete reason.
- **8.14.4** `probe_mlir_available()` MUST report `available: False` with the missing tool names when `mlir-opt` / `mlir-translate` are not on `PATH`. It MUST NOT claim native MLIR or GPU support that does not exist.
- **8.14.5** `mojo_marshal_cpython_interop` MUST bridge Python scalars and bytes to typed native values on the cold path only (`bool`→`bool`, `int`→`i64` truncated to 64 bits, `float`→`f64`, `bytes`→`[]u8`, `None`→`void`). Unsupported types MUST raise `E001` directing the caller to a typed native binding. Accessing `frame.f_locals` in a hot loop MUST raise `E007` under PEP 667. The hot-loop zero-boxing path MUST NOT be modelled by per-element `PyObject` boxing.
- **8.14.6** A change to this section MUST follow the versioning rule in 11.1 and MUST record the resulting boundary in Section 10.

**Acceptance criteria**

- `tests/test_mojo_bridge.py` covers origin declarations, borrows, lifetime matching, moves (use-after-move, double move, moving borrowed values), origin escapes, `UnsafeAnyOrigin` without annotation, buffer layout contiguity and SIMD lanes, kernel lowering, the MLIR probe, cold-path bridging for every supported type, and the PEP 667 hot-loop guard.

### 8.15 Elixir/OTP-inspired actor runtime (experimental)

- **8.15.1** `runtime/actor_otp/` is a deterministic, pure-Python runtime model that implements Erlang/OTP-style isolated actors, supervision, and let-it-crash fault handling. It is not part of the Python/native parity contract and MUST NOT be used to weaken a requirement that applies to those backends. It MUST NOT spawn OS threads or provide real BEAM/OTP semantics.
- **8.15.2** `otp_spawn_isolated_actor_process` MUST create an actor that owns its state and a structured mailbox. Messages MUST be deep-copied at the send boundary so an actor can never mutate another actor's state through a shared reference. Sending to a dead actor MUST raise `E001`; a full bounded mailbox MUST raise `E001`.
- **8.15.3** `otp_supervise_and_restart_children` MUST implement the `one_for_one`, `one_for_all`, and `rest_for_one` strategies. `one_for_one` restarts only the crashed child; `one_for_all` restarts every child; `rest_for_one` restarts the crashed child and every child started after it. A `RestartIntensity(max_restarts, window_seconds)` budget MUST be enforced; exceeding it MUST raise `E004` and escalate rather than restart indefinitely.
- **8.15.4** `otp_let_it_crash_quarantine_and_telemetry` MUST isolate child failures into structured `E001`–`E008` fault reports with a traceback and a boundary-safety flag, and MUST record telemetry in a bounded ring buffer (default 10,000 events) that drops the oldest event when full. Telemetry MUST NOT grow unbounded or crash the host.
- **8.15.5** The actor runtime MUST respect platform boundaries. A fault handler that attempts to touch `MAP_JIT`, PEP 667 frame locals, raw addresses, TOCTOU windows, or model-only paths MUST raise `E007`. Fault isolation MUST NOT crash unrelated subsystems.
- **8.15.6** A change to this section MUST follow the versioning rule in 11.1 and MUST record the resulting boundary in Section 10.

**Acceptance criteria**

- `tests/test_actor_otp.py` covers actor spawn and message delivery, isolation guarantees (initial-state copy and payload deep-copy), dead-actor sends, handler crashes, mailbox capacity and selective receive, all three supervision strategies, restart-intensity exhaustion and window reset, crash classification per exception class, boundary-violation rejection, and telemetry bounding and filtering.

### 8.16 Ownership and move checking

- **8.16.1** Polyglot MUST follow Rust ownership for owned values: `String`, `Vec<T>`, `HashMap`, user structs and enums are moved when used by value; integers, floats, `bool`, `char`, references and tuples of those are copied. A use of a moved binding MUST raise `E009`, naming the binding and the line of the move and/or the line of the reuse.
- **8.16.2** The check MUST run on the shared front end before either backend generates code, so a program the pass rejects is rejected by both backends with the same code, the same binding name and the same line pair. This parity is a property of the shared pass only: it says nothing about constructs the pass cannot see (8.16.5, 10.46, 10.55) and nothing about a backend's own compiler rejecting a program the front end accepted. A native-source rejection raised by `rustc` (`E004`/`E007`) has no Python equivalent, and that gap is recorded in 10.58 and README rather than claimed as parity. `polyglot explain E009` documents the rule for users.
- **8.16.3** Moving out of an owned container by index (for example passing `words[0]` where a `String` is expected) MUST raise `E009` with its own message, because indexing yields a place rather than a value. Cloning the element or taking a reference is the documented fix.
- **8.16.4** The first use of a moved value is reported; the pass MUST be deterministic and MUST stop at the first violation rather than emit a cascade. A diverging branch (`return`, `break`, `continue`, `panic!`) MUST NOT contribute its moves to the state after the branch, matching Rust, and an unconditional reassignment MUST make the binding live again.
- **8.16.5** The model is bounded and MUST NOT guess. Unknown types, method semantics the pass does not model, and moves through references are left to the backend. A construct the pass cannot prove MUST NOT be reported as an error.
- **8.16.6** `drop(x)` is the explicit early release of an owned value and is checked as a move-like event. Dropping a live binding makes it `dropped`; dropping an already moved binding reports `E009` with `kind = "moved"` (the move happened first); dropping an already dropped binding reports `E009` with `kind = "double-drop"` and names the earlier drop line. Dropping a `Copy` value, a literal, or a reference is a no-op and MUST be accepted.
- **8.16.7** A read of a dropped binding reports `E009` with `kind = "drop"`, naming the binding and the line of the earlier `drop`, which is the analogue of Rust's use-after-free rejection at compile time.
- **8.16.8** A borrow (`&x`, `&mut x`, or a binding initialized from one) makes the target borrowed for its live range. Moving or dropping `x` while a borrow is live MUST report `E009` with `kind = "borrow"`, and so MUST assigning to `x` while a borrow is live. This is the analogue of rustc's `E0505`/`E0506`, and it takes precedence over the plain use-after-move diagnostic, because the borrow is the reason the move is illegal.
- **8.16.9** The live range of a borrow is bounded by last use: a borrow whose holder is never read again in the function is dead, so a later move or `drop` of the target MUST be accepted. This is a bounded non-lexical-lifetime model, not full region inference; borrows that escape into a returned value, a struct field, or a closure are outside it (10.55).
- **8.16.10** A loop body MUST be evaluated to a header fixpoint: the body runs from the entry state, the entry and tail states are joined (`dropped` wins over `moved`, `moved` over `alive`), and the body runs again from the joined state. Only a violation the second pass proves is reported, so a binding that is reassigned before it is used inside the body MUST NOT be rejected, while a `drop` in the body correctly surfaces as a double drop.
- **8.16.11** `E003` signature errors on the host seam (8.9) MUST be reported before any `E009` ownership error. `backends/move_check.py::check_moves` is the single entry point for all ownership checking (host-seam arity scan, then the borrow/drop pass, then the move pass); both backends and the native code generator MUST call it, and calling it more than once MUST be idempotent. The Python backend lowers `drop` to a no-op runtime hook so that accepted programs stay runnable; it does not free memory, because Python already owns it.

**Acceptance criteria**

- `tests/test_move_parity.py` runs the same case table through both backends and asserts identical outcomes: allowed programs run with the same return value, rejected programs raise the same `E009` headline with the same line pair.
- `tests/test_ownership_drop.py` pins the `drop`/borrow contract: the three new `kind` values (`drop`, `double-drop`, `borrow`), the `Copy`/literal/reference exemptions, drop-after-move still reporting `kind = "moved"`, the bounded last-use rule, the loop fixpoint, the `E009` code with a headline naming the violation, and identical rejection on the Python and native backends.
- `tests/test_m7_diagnostics.py` covers `E001`–`E008` formatting; `E009` uses the same five-line form and prints a character span when the node has one.

### 8.17 Cluster membership, session routing, and split brain

- **8.17.1** `cluster_discover_and_heartbeat` MUST process a heartbeat batch in `(node, seq)` order, MUST join an unknown sender as a discovered member, and MUST ignore a repeated or older `seq` from the same node, reporting it as stale.
- **8.17.2** A heartbeat whose timestamp moves backwards MUST raise `E001`; a member silent longer than `ttl_ms` MUST be evicted from the membership view, marked dead, and reported. A non-positive `ttl_ms` MUST raise `E001`.
- **8.17.3** `cluster_route_session_typed_rpc` MUST reject a message whose role or type is not the first step of the supplied protocol (`E001`), a `schema_version` outside the supported set (`E007`), and an empty cluster (`E006`). The payload MUST round-trip through `encode_frame`/`decode_frame`; a mismatch MUST raise `E004`.
- **8.17.4** Routing MUST be deterministic: the target is selected by a hash of `route_key` over the sorted live node set, and the session id by a hash of `(route_key, direction, message_type, epoch)`.
- **8.17.5** `cluster_handle_partition_and_split_brain` MUST mark the largest group that reaches `total // 2 + 1` nodes writable, fence the remaining groups at a bumped epoch, and freeze the whole cluster (no epoch change, no writable group) when no group reaches quorum. Unknown nodes, overlapping groups, and an empty cluster MUST raise `E001`/`E002`.
- **8.17.6** A change to this section MUST follow the versioning rule in 11.1 and MUST record the resulting boundary in Section 10.

**Acceptance criteria**

- `tests/test_cluster_frontier.py` covers discovery, stale and backwards heartbeats, TTL eviction, route determinism, out-of-turn messages, unsupported codec versions, an empty cluster, majority fencing, frozen splits, overlapping partitions, and unknown nodes.

### 8.18 Deterministic simulation testing

- **8.18.1** `dst_virtualize_clock_and_scheduler` MUST order operations by logical time and break ties with a key derived from the seed, so the same operations and seed always produce the same trace.
- **8.18.2** The virtual clock MUST be monotonic. A negative timestamp or an operation scheduled before `start_ms` MUST raise `E001`.
- **8.18.3** `dst_inject_byzantine_and_io_faults` MUST draw its faults in a fixed order from a seeded generator, so the faulted operation list is a pure function of `(ops, seed, rates)`. Rates outside `[0, 1]` and unknown fault kinds MUST raise `E003`.
- **8.18.4** The supported faults MUST be `drop`, `duplicate`, `reorder`, `torn_write`, `lost_fsync`, and `bitflip`, and the report MUST count each injected fault.
- **8.18.5** `dst_bisect_and_minimize_schedule` MUST shrink a failing schedule by removing contiguous chunks while a caller-supplied deterministic oracle still fails, MUST return the probe count, and MUST stop at a hard probe budget instead of looping.
- **8.18.6** A change to this section MUST follow the versioning rule in 11.1 and MUST record the resulting boundary in Section 10.

**Acceptance criteria**

- `tests/test_dst.py` covers seed reproducibility, seed-dependent tie order, elapsed time, rejected timestamps, per-fault effects, rate validation, culprit isolation, the non-failing case, and the probe budget.

### 8.19 Hygienic cross-backend macros

- **8.19.1** `macro_resolve_hygienic_scopes` MUST rename template binders to `name#<scope>` and resolve template free references at the definition site as `name@<scope>`.
- **8.19.2** A free name that also exists at the call site MUST be recorded as captured and MUST be qualified, so a call-site binding cannot capture it. Unbound globals MUST stay bare.
- **8.19.3** `macro_expand_typed_ast_splice` MUST fill every hole exactly once, MUST reject an arity mismatch and an unfilled hole with `E002`, and MUST reject a concrete type mismatch with `E001`. `unknown` MUST be accepted for names.
- **8.19.4** Expansion depth MUST be capped; exceeding the cap MUST raise `E002` rather than overflow the stack.
- **8.19.5** `macro_verify_backend_expansion_parity` MUST lower the expanded tree on every requested backend, compare canonical opcode streams, and raise `E004` naming the divergent backend and the first divergent opcode. An unregistered backend MUST raise `E004`.
- **8.19.6** A change to this section MUST follow the versioning rule in 11.1 and MUST record the resulting boundary in Section 10.

**Acceptance criteria**

- `tests/test_macro_engine.py` covers binder renaming, definition-site qualification, capture reporting, bare globals, determinism, block scoping, hole filling, arity and type rejection, depth limits, parity success, divergence detection, and unfilled-hole rejection.

### 8.20 Shared-memory arena and borrow leases

- **8.20.1** `ipc_map_shared_ring_arena` MUST create a file-backed ring with a fixed header (magic, version, slots, slot size, next slot, head, tail, epoch, inflight). A foreign magic MUST raise `E008`, an unsupported version `E007`, a missing file without `create=True` `E006`, and a slot-count mismatch `E003`.
- **8.20.2** `push` MUST copy the payload into the next slot and return its index, MUST return `-1` when the ring is full or a lease is outstanding, and MUST raise `E003` for a payload larger than a slot.
- **8.20.3** `pop` MUST return a zero-copy `memoryview` into the mapping and MUST register it as in-flight until released; leases MUST release in FIFO order (`E003` otherwise).
- **8.20.4** `ipc_enforce_epoch_borrow_lease` MUST accept a lease only when its epoch equals the arena epoch, MUST raise `E002` for a stale epoch, and MUST allow one live lease per holder (`E003` on duplicates).
- **8.20.5** `ipc_reclaim_abandoned_slots` MUST require an epoch that advances past the current one (`E002` otherwise), MUST zero abandoned slot bytes, clear leases, reset the ring, and report evicted holders and dropped slots.
- **8.20.6** A change to this section MUST follow the versioning rule in 11.1 and MUST record the resulting boundary in Section 10.

**Acceptance criteria**

- `tests/test_ipc_arena.py` covers header initialisation, push/pop round-trip, zero-copy views, empty and full rings, lease-blocked overwrite, FIFO release, oversized payloads, two mappings sharing one ring, foreign files, missing files, slot-count mismatch, lease grant/release, duplicate holders, stale epochs, reclaim effects, and zeroed bytes on disk.

### 8.21 Bootstrapped compiler core

- **8.21.1** `bootstrap_stage1_compile_subset` MUST parse a subset of integer functions with `let`, `return`, `if`/`else`, calls, and `+ - * / < > ==`, type-check it, and lower it to canonical IR whose digest is a hash of the IR text.
- **8.21.2** Syntax errors and duplicate names MUST raise `E003`; unknown variables and return-type mismatches MUST raise `E001`; calls to undefined functions MUST raise `E006`.
- **8.21.3** `parse_ir` MUST accept only the canonical shapes `emit_ir` can produce and MUST raise `E008` otherwise, so the fixed-point check cannot pass by re-printing malformed IR.
- **8.21.4** `bootstrap_verify_stage2_fixed_point` MUST re-read and re-emit the IR and MUST require the digest to repeat within a bounded number of rounds; failing to reach a fixed point MUST raise `E004`.
- **8.21.5** `bootstrap_diff_stage_ir_hashes` MUST report digest equality and, when they differ, the first differing IR line.
- **8.21.6** A change to this section MUST follow the versioning rule in 11.1 and MUST record the resulting boundary in Section 10.

**Acceptance criteria**

- `tests/test_bootstrap.py` covers canonical lowering, digest stability, syntax/type/undefined-function errors, duplicate parameters, the Zig demonstration emitter and its documented limit, IR round-tripping, the fixed point, malformed IR, digest diffing, and whitespace-insensitive parsing.

### 8.22 Rust ergonomics: trait plans, borrow splitting, and async boundaries

- **8.22.1** `backends/rust/traits_ext` MUST plan three type-system capabilities without invoking Cargo: coherent extension (`rste_impl_plan`), blanket adapter composition (`rste_compose`), and disjoint fast-path dispatch (`rste_fast_path`), plus the associated-type shapes for iterator and `Try` adapters (`rste_iter_adapter`, `rste_try_adapter`).
- **8.22.2** `rste_impl_plan` MUST enforce the orphan rule: an impl is allowed when this crate owns the trait or the self type, and MUST raise `E002` when it owns neither. Two concrete impls for the same trait and self type MUST raise `E002` naming both positions.
- **8.22.3** A blanket impl and a concrete impl for the same trait MUST raise `E002` unless the concrete type appears in the blanket impl's explicit exclusion list; overlapping plans MUST report `requires_specialization` instead of claiming stable-Rust support. `rste_impl_plan` MUST NOT present a plan that needs nightly `specialization` as stable.
- **8.22.4** `rste_compose` MUST apply adapters in declaration order, only when every `requires` bound is already available or provided by an earlier adapter, and MUST raise `E005` on an adapter cycle and `E002` on an unreachable target naming the missing bounds.
- **8.22.5** `rste_fast_path` MUST require explicit `covers` per arm, MUST raise `E002` when two arms cover a shared type or when `exhaustive=True` has no fallback, and MUST report `requires_specialization` for any arm whose `covers` spans more than one type or is a generic `Copy` bound. The returned arm order MUST put fast paths before the fallback.
- **8.22.6** `backends/rust/borrow_ergo` MUST plan disjoint field and slice-window splits (`rsbe_split_fields`, `rsbe_split_windows`), generational arena shapes (`rsbe_arena_plan`), and reverse-order cleanup guards (`rsbe_scope_exit`). A split while a whole-struct borrow is live MUST raise `E002`; overlapping windows MUST raise `E002` naming both ranges; an out-of-bounds window MUST raise `E001`.
- **8.22.7** `rsbe_arena_simulate` MUST run the slot/epoch bookkeeping the emitted Rust would use and MUST refuse a key whose epoch does not match the slot's generation, even when the slot is alive again after reuse. A slot whose generation reaches the configured limit MUST be reported burned rather than wrapped.
- **8.22.8** `backends/rust/async_interop` MUST provide structured error chains (`rsai_error_chain`), non-short-circuiting aggregation (`rsai_aggregate`), a retry schedule with explicit cancellation checkpoints (`rsai_retry_plan`), a budget allocator that sums exactly and refuses an infeasible budget (`rsai_deadline_plan`), a commit/rollback plan that refuses a step with no commit point (`rsai_cancel_scope`), and typed PyO3 conversions (`rsai_convert_result`, `rsai_convert_enum`).
- **8.22.9** `rsai_gil_plan` MUST raise `E002` when a Python-object operation is declared inside a GIL-released region or when an operation is declared both released and held. The plan MUST name the operations that need the GIL back.
- **8.22.10** All three packages MUST raise `compiler.frontend.errors.PolyglotError` with the framework codes (`E001` invalid name/value, `E002` unsatisfiable obligation, `E003` API misuse, `E005` cycle), MUST be deterministic for a given input, and MUST NOT claim a performance or soundness property the plan does not establish. The limits are recorded in 10.56.
- **8.22.11** A change to this section MUST follow the versioning rule in 11.1 and MUST record the resulting boundary in Section 10.

**Acceptance criteria**

- `tests/test_traits_ext.py` covers orphan-rule acceptance and refusal, duplicate concrete impls, blanket-plus-concrete refusal with the exclusion-list escape, composition order, cycles, unreachable targets, disjoint and overlapping dispatch arms, the specialisation flag, and iterator/GAT shapes.
- `tests/test_borrow_ergo.py` covers field and window splitting, whole-struct borrow refusal, overlap and bounds errors, arena capacity/generation limits, stale-handle refusal after slot reuse, burned slots, full arenas, `clear`, and reverse-order cleanup.
- `tests/test_async_interop.py` covers chain depth and unknown codes, aggregation ordering/dedupe/limit, retry schedule shape and checkpoints, deadline exactness and infeasibility, commit/rollback ordering, GIL region refusal, and result/enum conversions including a reference payload.

### 8.23 Bounded syntax, diagnostics, and codegen expansion

- **8.23.1** Both backends MUST lower the bounded syntax set: `while let PATTERN = EXPR`, `let PATTERN = EXPR else { DIVERGE }`, struct update syntax with `..base`, simple `type Name = Type;` aliases, a simple `use path::To::Item;`, an inline `mod name { ... }` item block, and labelled `break`/`continue` for `loop`, `while`, and `for`. A missing struct-update field is copied from the base, explicitly supplied fields win, and a Python `..base` reads fields without mutating the base. Labelled control flow in the Python backend lowers through boolean flags so a non-innermost target propagates outward; native code uses Rust labels. Alias generics, external module files, aliases and globs in `use`, and tuple-pattern rewrites in `for` are outside this batch. See 5.9, 6.5, 9.2, and 10.59.
- **8.23.2** `E009` MUST be a registered public diagnostic with the description `ownership, move, drop, or borrow violation`, the help text `clone the value or end the borrow before the move`, C-ABI errno `22`, the symbolic name `ownership_violation`, and `recoverable = false`. `runtime.diagnostics.ERROR_CODES`, `zig.abi`, and the ABI contract verifier MUST mirror that registration, and the language server MUST surface `E009` like the other public codes. The shared ownership pass still decides `E009` once before either backend runs. See 2.9.2 and 8.16.
- **8.23.3** Language-server diagnostics MUST come from recovering rather than strict parsing, so independent syntax errors in one document are all published in one notification. Internal spans remain Python character offsets; outgoing LSP ranges and incoming LSP positions are converted between character offsets and UTF-16 code units. Non-BMP text before a diagnostic MUST NOT shift the reported LSP column. See 9.22 and 10.40.
- **8.23.4** A const pattern MUST lower to the named constant path in both backends. A macro pattern MUST be rejected by `backends.errors.reject_pattern_macro` with `E007`, the message naming the macro path, and the parsed span; the same rejection MUST be used by both backends before code generation. See 4.1.1 and 10.16.
- **8.23.5** The Python backend MUST guard an out-of-bounds index assignment target, including compound assignment, with the same `E002` location as an out-of-bounds index read. The native backend MUST NOT synthesize a located guard for assignment; it keeps Rust's own bounds check and panic. See 2.9.1 and 10.54.
- **8.23.6** Iterator-returning standard-library methods MUST be eagerly materialized as lists in the Python backend and vectors in the native backend, so PyO3 boundaries never expose a lazy Rust iterator. String mutators MUST be lowered by statement-level rebinding in the Python backend because Python strings are immutable; `remove` and `split_off` return the new string together with the extracted value. See 7.2.1, 7.2.2, and 10.59.
- **8.23.7** Native code generation MUST emit `#[inline]` and `#[cold]` on functions, `#[must_use]` only on `Result`-returning functions, and `#[repr(transparent)]` only on a single-field struct with no compiler-inserted borrow state. An invalid `#[repr(transparent)]` MUST raise a located translation error. Top-level generated runtime helpers MUST carry a local `#[allow(dead_code)]`; other parsed attributes remain tooling metadata unless another section defines them. See 10.59.
- **8.23.8** An immutable `&String` parameter MUST lower to `&str` in both backends. An immutable `&Vec<T>` parameter MUST lower to `&[T]` inside generated Rust; because PyO3 cannot extract a generic slice, an exported function keeps a public owned `Vec<T>` wrapper that forwards to an internal slice implementation. Local borrowed-slice bindings and slice pattern matches MUST work without copying through methods that expect a `Vec` receiver. See 10.59.
- **8.23.9** `warn_unreachable_after_return` MUST be called from shared feature validation and MUST emit one `UserWarning` per block whose first `return` is followed by a statement or tail expression. The warning MUST name the `line:col` of the unreachable node and MUST NOT change program execution. See 9.23 and 10.59.
- **8.23.10** The paired standard-library batch MUST support `Vec::{drain, extract_if, resize_with, fill_with, sort_unstable_by, partition_point, binary_search_by, binary_search_by_key, swap_with_slice}`, `String::{replace_range, insert, insert_str, remove, truncate, split_at, split_off, retain, match_indices, rmatch_indices, split_inclusive, rsplit_inclusive}`, `HashMap::entry(k).insert(v)`, `BTreeMap::{first_key_value, pop_first, range}` including an inclusive range, and `HashSet::is_subset`. Numeric comparators return a negative, zero, or positive value; native lowering bridges that convention to `Ordering`. A one-argument `Vec::extract_if` lowers to a full-range native `extract_if`. `swap_with_slice` is equal-length only and the Python helper raises on a length mismatch. Native `rsplit_inclusive` is emitted with `split_inclusive` plus a reversed iterator, and BTreeMap `Option` results keep the language's tuple payload. See 7.2.1, 7.2.2, 7.2.7, 7.2.8, and 10.59.
- **8.23.11** A comparison whose two operands are literals of the same kind MUST be folded to `true` or `false` in generated Rust. Folding MUST NOT propagate through bindings, calls, or arithmetic, and comparisons involving a non-literal operand MUST keep their normal lowering. See 10.59.
- **8.23.12** `#[repr(C)]` on a concrete struct MUST select declaration-order layout: the Rust backend emits `#[repr(C)]`, C99 keeps its plain `typedef struct` field order, and Zig emits an `extern struct`. Python keeps dict field semantics, so the attribute changes no observable value behaviour there. A concrete `#[repr(packed)]` struct MUST emit `#[repr(C, packed)]` on Rust, a packed `typedef struct` on C99 and a Zig `packed struct`; its fields MUST be integers or bool, because a float or pointer has no byte contract here. A generic `#[repr(C)]` or `#[repr(packed)]` struct MUST be rejected where the backend cannot instantiate one layout. `#[repr(transparent)]` keeps the single-field validation in 8.23.7. See 10.253.
- **8.23.13** The five-line diagnostic block that `check`, `run`, `build` and `fix` print MUST be localised at the printing boundary, not inside the exception: the block keeps its shape (`code`, message, one indented entry per label, and the source frame), the code's catalogued title, meaning and tip replace the header sentence, and the sentence the compiler actually raised is kept verbatim under a `原文` label so the exact wording stays available for a test or a bug report. No flag means the block is printed exactly as raised, which is the default; only languages listed in `api/diag_lang.ENVELOPES` (`zh-Hant`, and `zh-Hans` for the simplified catalog) get that frame; a catalog without an envelope MUST keep the whole English block rather than printing an English frame around translated prose, and a diagnostic with no stable code MUST stay English because no catalog entry can head it. `--lang en`, `POLYGLOT_LANG=en` or an unknown-but-valid non-envelope catalog MUST reproduce the compiler's block byte for byte. Machine-facing surfaces — the language server's diagnostics, `--json` payloads and in-process exception messages — stay English. See 10.120 and 10.254.

**Acceptance criteria**

- `tests/test_syntax_batch.py`, `tests/test_codegen_batch.py`, `tests/test_native_n3.py`, `tests/test_native_n4.py`, and `tests/test_native_n7_map.py` cover the paired Python/native surface in 8.23.

- `tests/test_lsp.py` covers recovered multi-diagnostics and UTF-16 positions; `tests/test_runtime_failures.py` covers the Python index-assignment guard; `tests/test_native_n2a_patterns.py` covers shared macro-pattern rejection; `tests/test_flow_diagnostics.py` covers the unreachable-after-return warning.

### 8.24 Language edges: nested data, scalar borrows and callables

This section collects the shapes that cross the boundary between the
expression grammar and a backend's representation. Each clause names the lanes
that must lower it; a lane not named MUST refuse it by name rather than emit a
wrong value. `docs/language-edges.md` is the reader's map and a test name follows
every claim here.

- **8.24.1** Nested struct access and a nested `Struct` pattern MUST lower on
  python and c99. A `PatStruct` field that is itself a `PatStruct` recurses into
  `scrut.field`; a field declared by name but absent from the struct MUST be
  refused by name; field order MUST remain the declared order. Reading
  `outer.inner.x` and matching the same depth MUST produce the same values.
  See 8.23.39 and 10.295.
- **8.24.2** An or-pattern inside a struct field, a `name @ subpattern` binding
  and a nested pattern guard MUST be lowered on python and c99. A guard MUST see
  both the outer and the inner bindings. An or-pattern whose alternatives bind
  different names MUST be refused, because the arm's binding set would differ
  per alternative. See 8.23.39 and 10.295.
- **8.24.3** A scalar `&T` or `&mut T` parameter MUST cross a call as a real
  pointer on python and c99: `fn inc(r: &mut i64)` MUST write the caller's
  binding, and `fn add_one(r: &i64)` MUST read the same slot. A write through
  the reference MUST be visible to a later read in the caller, and a second call
  MUST see the first call's write. A scalar borrow is not a copy, and a backend
  that cannot represent it MUST refuse by name. A reference in an exported
  foreign signature remains `FFI001` (see 8.23.39 and [ffi.md](ffi.md)).
  `docs/language-edges.md` records the cell/pointer representation.
- **8.24.4** A `fn(A) -> R` type MUST be a first-class value on python, native
  and c99. It MUST be accepted as a parameter and as a local binding, and a
  direct call through either MUST invoke the stored function. On c99 the type
  MUST lower to a C function pointer, including the `(*)` spelling in a
  declaration. This is **not** an FFI callback: `fn(...)` in an exported
  signature remains `FFI003`, and no header declares a function-pointer
  parameter.
- **8.24.5** `Option`/`Result` combinators that take a closure value
  (`Option::map`, `Option::and_then`, `Result::map`, `Result::and_then`) MUST be
  lowered on python and native. The c99 lane MUST refuse a closure-taking
  combinator by name; its `Option`/`Result` tagged values are still lowered for
  `is_some`/`is_none`/`unwrap_or` and for `match`. Type-aware dispatch MUST NOT
  rewrite a receiver whose type is unknown (SPEC 5.7).
- **8.24.6** A borrow of a trait object, `&dyn Trait = &value`, MUST dispatch
  through the trait's declared method table on python. Native MUST NOT be
  claimed by this clause. A `Box<dyn Trait>` built from a struct literal MUST
  lower on python, c99 and zig; c99 uses a generated vtable, and a `&mut self`
  method, a method with parameters, a missing impl or a payload trait with two
  ambiguous bounds MUST be refused by name. Zig does not drop a boxed value at
  scope exit (SPEC 10.148). The FFI boundary exports none of these (`FFI003`).
- **8.24.7** `String::len()` MUST be the UTF-8 byte length on python, native,
  c99 and wasm. A multi-byte character MUST count as its encoded bytes, not as
  one character. A `String` crossing the C ABI carries the same byte count in
  `poly_string.len`; the boundary MUST NOT trim, re-encode or count code points.
- **8.24.8** `std::cmp::max` and `std::cmp::min` MUST lower as value comparisons
  over their two arguments on python, native and c99. The c99 form is
  `((a) > (b) ? (a) : (b))`, with the min mirror. A three-argument or
  closure-taking variant is outside this clause and MUST be refused by name.
- **8.24.9** No clause in 8.24 creates a foreign callback, a variadic export, a
  multiple-return ABI or an exported enum. Those remain outside v1; a backend
  that would need one MUST refuse instead of approximating it. The language
  surfaces above do not relax the FFI rule in `docs/ffi.md`.

**Acceptance criteria**

- `tests/test_tier3_language_edges.py` covers 8.24.1-8.24.8 on the lanes each
  clause names: nested struct and nested or-pattern on both lanes, scalar
  `&mut`/`&` on both, `std::cmp` on both, `Option` helpers and `&dyn` on python,
  a function-pointer parameter and local on both, and UTF-8 `len` on both.
- `tests/test_ffi_export.py` proves that the FFI boundary refuses a reference
  and a function pointer (`FFI001`/`FFI003`) while the language accepts them
  (8.24.3, 8.24.4, 8.24.9); `tests/test_ffi_export_structs.py` proves the struct
  shapes the boundary does carry.
- `examples/language_edges.poly` runs on the python lane and exercises 8.24.1-8.24.8
  in one file.
- `docs/language-edges.md` and `docs/ffi.md` agree on which lane carries which
  shape; a change to a lane's capability MUST update both.

### 8.25 The opt-in GUI stack (`std:gui`)

- **8.25.1** `std:gui` MUST be a pure `.poly` module: a software raster, an
  embedded bitmap font and a flat widget tree. It MUST NOT wrap a platform
  toolkit, a window system or a graphics library. `Image` stores one packed
  ARGB `i64` per pixel; `fill_rect`, `stroke_rect`, `line`, `circle`,
  `fill_round_rect` and `blit` MUST clip to the surface rather than refuse an
  out-of-bounds coordinate. `set_clip`/`reset_clip` MUST intersect subsequent
  raster writes with one explicit rectangle; blend modes `0`–`3` and linear,
  bilinear and radial gradients MUST be raster loops, not host calls.
  `stroke_circle`, `fill_triangle` and `fill_polygon` MUST be direct pixel
  operations; `fill_polygon` is a convex fan and MAY refuse to split a concave
  polygon.
- **8.25.2** Alpha compositing MUST be source-over with integer arithmetic:
  a 50% black source over opaque white produces channel value `127`. A
  translucent source leaves an opaque destination; a transparent source leaves
  the destination unchanged.
- **8.25.3** Text MUST default to the embedded public-domain 8x8 bitmap font,
  not a host font. A glyph is eight rows; in that face a non-ASCII byte has no
  glyph and MUST render as `?` rather than guessing a character. The default
  `text_width` and `text_height` MUST advance by `9 * scale` per byte and
  `10 * scale` per line respectively, so a caller can lay out without asking
  the host. `std:gui` MUST also load external bitmap fonts through `std:fs`:
  `load_fnt_font` (fixed-cell hexadecimal text), `load_xbm_font(map, atlas)`
  (XBM atlas plus text map) and `load_bdf_font` (BDF 2.1 `ENCODING`, `DWIDTH`,
  `BBX`, `BITMAP`). `load_font(path)` MUST dispatch `.bdf` to BDF and other
  paths to the fixed-cell reader. A loaded `Font` MUST expose `name`, `width`,
  `height` and `glyphs`; each `FontGlyph` MUST carry code, width, height,
  advance, stride and row bit masks. External `text_width`/`text_height` MUST
  use the glyph advance and `(height + 2) * scale`; a missing code MUST fall
  back to `?`, and to no glyph when the font has no `?`. `App::set_font` MUST
  switch labels, buttons, text boxes and the titlebar caption; `get_font` MUST
  return a clone. Lookup is by byte, so only single-byte ASCII codes are
  addressable; no shaping, kerning, composite glyph or system-font fallback is
  claimed.
- **8.25.4** `App` MUST hold an ordered `Vec<Node>` of panels, labels, buttons
  and single-line text boxes. `column(area, gap)` MUST stack every node whose
  `flow` flag is true in insertion order and return the used height;
  `place(id, rect)` MUST set an explicit rectangle and clear the flow flag.
  `grid(area, columns, gap, row_height)` MUST arrange flow nodes in fixed
  columns, measure the tallest flow node when `row_height <= 0`, and return the
  used height. `align(id, area, horizontal, vertical)` MUST move a node without
  resizing it and clear its flow flag; `align_rect` and `Rect::pad` MUST be
  pure geometry helpers with codes `0` start, `1` centre and `2` end. Hit
  testing MUST walk the node list in reverse so the last added clickable node
  wins. A callback has type `fn(i64) -> ()` and receives the node id; a
  disabled or invisible node MUST NOT fire.
- **8.25.5** Pointer entry points are `mouse_move`, `mouse_down` and
  `mouse_up` in content coordinates. A click MUST fire only when press and
  release land on the same enabled button; a press that ends outside MUST
  cancel. `key(9)` MUST move focus to the next enabled button and wrap;
  `key(13)` and `key(32)` MUST activate the focused button. A focused text box
  MUST consume printable ASCII `32..=126` and `key(8)` as Backspace, MUST fire
  its submit callback on `key(13)`, and MUST hand `key(9)` to the next enabled
  focusable widget. `pressed` MUST return to `-1` after every release.
  `set_draggable(id, true)` MUST make any node movable by `mouse_move`; a move
  beyond 3 px MUST set `drag_moved`, fire `on_drag(id)`, and suppress the click
  on release.
- **8.25.6** `render()` MUST return the outer window, including a 34-pixel
  titlebar, and `render_content()` MUST return the body only. `save_ppm()`
  MUST write a Netpbm P3 capture through `std:fs`; no PNG, JPEG or binary
  framebuffer encoder is claimed. `App::advance(now_ms)` MUST accept a
  monotonic millisecond timestamp, update elapsed/delta time, the frame timer
  and active tweens, and return whether a repaint is needed. `note_frame()`
  MUST increment the presented-frame count and clear the repaint flag;
  `poll_timeout_ms()` MUST suggest a presenter wait. `polyglot window` MUST
  drive all three.
- **8.25.7** The Python lane MUST execute the raster, embedded and external
  font loading, text editing, drag, grid/alignment, animation, timer, event
  routing and PPM capture. A lane that cannot represent `Vec<Node>` or an
  `fn(i64) -> ()` field MUST refuse the module instead of approximating the
  widget tree; C99 refuses for that reason. No clause in 8.25 creates a
  platform window, a foreign callback or a new FFI export shape; 8.26 specifies
  the presenter as a separate host library.
- **8.25.8** A platform presenter is a separate concern, specified in 8.26:
  it creates a window, uploads `render_content()` pixels, translates native
  events into 8.25.5 calls and requests a frame. Part 8.25 itself guarantees
  only the model and the headless PPM capture.

**Acceptance criteria**

- `tests/test_stdlib_gui.py` executes clipping, blend modes, primitives,
  gradients, alpha compositing, exact embedded font pixels and metrics, `.fnt`,
  XBM and BDF loading, `App::set_font`, column/grid
  layout, alignment, text editing, drag suppression, tweens, the frame timer,
  pointer/keyboard dispatch and a PPM capture on the Python lane.
  `tests/test_gui_presenter.py` MUST prove that `run_window` ticks the timer and
  repaints without a display.
- `examples/gui/hello.poly` renders the documented window and writes
  `build/gui_hello.ppm`; `examples/gui/hello.png` is that capture converted
  for display only. `examples/gui/form.poly` MUST exercise the text box, drag,
  grid, timer and tween and write `build/gui_form.ppm`.
- `docs/std-gui.md` states the same lane support and limits as 8.25.7–8.25.8
  and the presenter status in 8.26; a change to the GUI surface MUST update
  both.

### 8.26 Platform presenters

- **8.26.1** A platform presenter MUST be a C shared library implementing the
  ABI in `gui_platform/presenter.h`: `polygui_open`, `polygui_present`,
  `polygui_poll`, `polygui_native_handle`, `polygui_close` and
  `polygui_last_error`. It owns a window and a frame buffer; it MUST NOT
  implement widgets, layout, fonts, hit testing or focus. Pixels are packed
  `0xAARRGGBB` in row-major order.
- **8.26.2** The presenter MUST expose `CLOSE`, `EXPOSE`, `RESIZE`, `MOVE`,
  `DOWN`, `UP` and `KEY` events. Pointer coordinates MUST be client-area
  pixels with the origin at the top-left. `KEY` MUST report the
  platform-independent codes 9 (Tab), 13 (Enter), 32 (Space) and 27 (Escape)
  where the host keyboard produces them.
- **8.26.3** The X11 presenter (`presenter_x11.c`) MUST use Xlib, require a
  display of at least 24 bits, create a normal window, upload an XImage and
  pump `Expose`, `ConfigureNotify`, pointer and keyboard events. It MUST be
  built and tested under Xvfb; `tests/test_gui_presenter.py` verifies a
  presented pixel, pointer events and Tab.
- **8.26.4** The Win32 presenter (`presenter_win32.c`) MUST use `user32` and
  `gdi32` and upload a top-down 32-bit DIB. The Cocoa presenter
  (`presenter_cocoa.m`) MUST use AppKit and CoreGraphics and open on the
  process main thread. Both sources MUST ship with the repository, but neither
  may be claimed as executed without a build and run on its own operating
  system; this Linux checkout does not provide that.
- **8.26.5** `polyglot window FILE` MUST compile FILE on the Python lane, call
  its top-level `app() -> App`, open a presenter, present `render_content()`
  and forward events through App's `mouse_move` / `mouse_down` / `mouse_up` /
  `key`. `--frames N` MUST exit after N frames and `--capture PATH` MUST write
  the final `render()` as a PPM. A file without `app() -> App`, a missing
  display, a missing compiler or a failed build MUST be an error, not a silent
  success.
- **8.26.6** A windowed presenter MUST NOT use `render()` as its client area,
  because that image includes the 34-pixel titlebar the OS already draws.
  `render()` remains the headless capture path. A presenter MUST NOT claim
  PNG/JPEG encoding, accessibility, IME, HiDPI scaling or clipboard support.

**Acceptance criteria**

- `tests/test_gui_presenter.py` builds the X11 presenter, presents a known
  pixel, reads it back from the X server, routes pointer down/up/move and Tab,
  and drives `polyglot window --frames 1 --capture` under Xvfb.
- `examples/gui/window.poly` defines `app() -> App`; `examples/gui/window.png`
  is a screenshot of the X11 window, not a library encoder.
- Win32 and Cocoa presenters are present in `gui_platform/`; their status is
  “source shipped, not executed here” in `docs/std-gui.md` and
  `docs/backends.md`.

### 8.27 Print and display builtins

- **8.27.1** `print`, `println`, `eprint`, `eprintln` and `print_debug` are
  builtin call forms, not library functions. Each takes zero or more positional
  values, a literal `sep` (default one space) and a literal `end` (default one
  newline). `eprint`/`eprintln` write to standard error; the others write to
  standard output. `print_debug` renders aggregates with their structure, while
  `print` renders scalars and strings as text.
- **8.27.2** Positional values MUST precede `sep` and `end`. `sep` and `end`
  MUST be string literals, because the native lane needs the separator at compile
  time; an unknown keyword or a positional value after a keyword is `E003`.
  Passing `sep` or `end` positionally is not special: those strings are ordinary
  values.
- **8.27.3** A string argument MAY contain `{expression}` holes; each hole is
  parsed as an expression in the enclosing scope and filled with its value.
  Formatting specs (`{expression:spec}`) are passed through where the lane
  supports them. `{{` and `}}` remain literal braces, and a brace body that is
  not a valid expression is left in the string rather than guessed at.
- **8.27.4** Python and native lanes print every scalar, `String` and aggregate
  the language enables, and agree on `true`/`false`, integral floats and
  structural container output. The c99 lane prints scalars and strings and
  rejects aggregate values with `E003`; the wasm lane prints scalars, strings
  and the structural aggregates it already materialises, and reports `eprint`
  as unavailable because its host has no stderr import.
- **8.27.5** `print` borrows its arguments; `print(v); print_debug(v);` MUST be
  accepted. The infallible forms return unit, so they may be used as a statement
  or in a block position. A write that does not end in a newline MUST be
  flushed before the program exits.
- **8.27.6** `try_print` and `try_eprint` accept the same values, `sep` and
  `end`, and return `Result<(), IOError>`; `IOError` is `String`. The Python
  and native lanes report a failed write as `Err(message)`, so `try_print(...)?`
  propagates it through a `Result`-returning function. The c99 and wasm lanes
  reject these builtins with an explicit diagnostic instead of pretending the
  error is recoverable.
- **8.27.7** `std:fmt` defines the `Display` and `Debug` traits. `Display`
  declares `fn to_display(&self) -> String`; `Debug` declares
  `fn to_debug(&self) -> String`.  `print` consults `Display`, and
  `print_debug` consults `Debug`.  The distinct method names let one type
  implement both traits.  The native lane forwards a written
  `Display`/`Debug` implementation to Rust's `core::fmt` traits, so user types
  keep one rendering across lanes. A type without either shape is rejected by
  the lane rather than
  printed as a host `repr`.

**Acceptance criteria**

- `tests/test_print_builtins.py` covers multiple values, `sep`, `end`,
  interpolation, booleans, floats, `print_debug` borrowing a `Vec`, `eprint` on
  stderr, and the scalar subset shared with c99/wasm.
- `tests/test_print_ultimate.py` covers expression holes on all four lanes,
  `Display`/`Debug`, `try_print` with `?`, the c99/wasm unavailability contract,
  wasm debug quoting, and the keyword/literal diagnostics.

## 9. Toolchain and Delivery

- **9.1** The toolchain MUST include a lexer, a parser, an AST, both backends, diagnostics that map native errors to source positions, and a module mechanism.
- **9.2** The module mechanism MUST provide a one-way inclusion directive. `include!("path/to/file.poly");` at item position parses the included file and splices its items at the include site. Relative paths resolve relative to the including file's directory; absolute paths are allowed. Included files MAY contain includes recursively. Cyclic includes MUST be detected and rejected with a five-line error that prints the include chain. A simple `use path::To::Item;` declaration and an inline `mod name { ... }` item block MUST be supported in both backends; a semicolon-only `mod name;` is parsed but loads no external file. Aliases, globs, external module files, and a full module resolver remain Deferred. See 8.23.1 and 10.23.
- **9.2.1** A bundled standard-library namespace MUST be available as `std:`. `include!("std:<name>");` resolves the name inside the packaged `stdlib/` directory and appends `.poly` when the name has no suffix. The equivalent bare `include("std:<name>");` form MUST be accepted at item position. Names that are absolute, escape `stdlib/`, or do not name a module MUST be rejected with `E006`; cyclic standard-library includes MUST still report `E005`.
- **9.2.2** Standard-library includes MUST be deduplicated by resolved path across the whole program expansion. Ordinary (non-`std:`) includes remain textual and MAY splice duplicate items, preserving the pre-v0.3.8 contract.
- **9.2.3** The bundled standard library MUST consist of pure `.poly` modules: `fmt`, `math`, `algo`, `str_utils`, `fs`, `collections`, `numpy`, `linalg`, `random`, `gui`, and `prelude`. `prelude` includes the core modules; `gui` is opt-in and is deliberately not included, because its embedded font and widget tree should not be paid for by a program that does not draw. `numpy` may be re-included by `linalg` and `prelude` without duplicating `NdArray` or its impl blocks. The `stdlib/` package and its `.poly` files MUST ship with the wheel.
- **9.3** Diagnostics MUST map native errors back to original source lines and MUST include a stable error code and, where available, a character span.
- **9.4** A command-line interface SHOULD provide a run command and a build command.
- **9.5** The README Quick Start MUST allow a new user to run a first program without reading this specification.
- **9.6** Installation SHOULD be a single package installation. The Python backend MUST have no native dependencies.
- **9.7** The test suite MUST be runnable on the platforms listed in the README. A known environment-dependent failure that is recorded in Section 12 does not invalidate an acceptance criterion; an unrecorded failure does.
  - **9.7.1** An environment-dependent failure is recorded in 12.1 with the platform and failure signature. A failure signature is the exception type plus the first line of the traceback that identifies the failure site. If the signature changes, the recording MUST be updated.
- **9.8** A criterion marked **Blocked** in Section 12 MUST be re-evaluated once the test suite baseline is restored.
- **9.9** The Python backend MUST support Python 3.10 or later. Interpreters older than 3.10 MUST NOT be claimed as conforming.
- **9.9.1** The floor is syntactic first: the source is written in grammar that exists in 3.10, and `python3.10 -m compileall` over the package is the audit that keeps it so. `[tool.ruff] target-version = "py310"` turns a 3.11+/3.12+ construct into a lint error, so a newer construct cannot enter the tree unnoticed.
- **9.9.2** Annotations are the part that is not syntax. Python 3.14 defers annotation evaluation through PEP 649; on 3.10–3.13 the same deferral comes from `from __future__ import annotations`, which every module and every generated test module carries. Without it, `def add(a: i64) -> i64` raises `NameError` at definition time, before a decorator that implements an inline language can read the source. A module added without that import is a defect, not a host limitation.
- **9.9.3** Two standard-library conveniences are 3.11-only and are served by `_compat`: `tomllib` falls back to `tomli`, which `pyproject.toml` declares as a conditional dependency below 3.11, and `typing.Self` falls back to a `TypeVar`, which is safe because the annotation is never evaluated.
- **9.9.4** The CLI MUST check the floor before it parses arguments and MUST exit with code 2 on an older interpreter, printing one `error:` line naming the required and the actual interpreter and one `help:` line naming PEP 649 and the `Host interpreter` section of `docs/backends.md`. It MUST NOT surface the failure as a traceback, an internal exception, or a `NameError` from a later stage.
- **9.10** The CLI MUST provide `run`, `build`, and `check` subcommands. Errors MUST use the five-line format of 2.4.7.
- **9.11** The package MUST be installable as `pip install polyglot-lang`. The Python backend MUST have no native dependencies; the native backend MUST document its Rust toolchain requirement.
- **9.12** The toolchain MUST expose a stable registry of 100 numbered framework functions spanning lexing/parsing, types/monomorphization, IR/optimization, both backends, hot-patching, concurrency, diagnostics, CI gates, and docs/regression harnesses. `framework_functions.validate_registry()` MUST confirm contiguous numbering, unique names, and importable callables. See `docs/framework_functions.md`.
- **9.13** A deterministic differential fuzzer MUST generate valid programs covering recursive generic structs/enums, `vec!` element propagation, trait bounds and impls, match guards, arithmetic/boolean control flow, and E001–E008 cases; execute each case through the Python and native backends under isolated cache scopes; compare normalized values, side effects, and structured error codes; and save minimal seed/source artifacts only on mismatch. Clean runs MUST NOT create working-tree files. `tools/diff_fuzz.py --seed N --case-count M --json` MUST be reproducible for a fixed seed.
- **9.14** A unified release gate MUST run ruff format/lint, scaffold drift verification, core pytest suites, bounded fuzz seeds, isolated `cargo check`/`cargo clippy`, docs sync/lint, and a git worktree check in a fixed order, aggregate them with `ci_generate_release_gate_report`, and exit non-zero on any blocker. `--quick` and `--full` MUST select bounded and extended verification respectively.
- **9.15** The CLI and visualizer MUST expose session telemetry containing compile-phase timings, cache hits/misses by scope and rebuild reason, monomorphization specialization counts, and hot-patch capability/epoch/rollback/event status. Telemetry payloads MUST be JSON-safe, MUST report graceful empty states, and MUST NOT leak absolute local paths. Model-only hot-patch boundaries (MAP_JIT, PEP 667, raw-address TOCTOU) MUST remain visible in capability metadata.
- **9.16** Wheels and sdists MUST ship every module referenced by the 100-function registry. `tests/` stays out of wheels, so framework functions 94–100 resolve through the installable `regression.harness` package; `tests/regression_harness.py` is only a compatibility re-export. Cargo metadata MUST be complete enough for `cargo package` to run without manifest warnings, and builds MUST use isolated cache/target directories outside the workspace.
- **9.17** The fuzzer corpus MUST cover Option/Result flows, strings and floats, collections, stdlib includes, and hotpatch-shaped immutable state in addition to the categories in 9.13. Native-unsupported templates MUST be reported as skips with a reason, never as fabricated mismatches. Mismatches MUST be shrunk before artifact emission, with a bounded number of additional native builds, so saved reproducers are minimal.
- **9.18** Telemetry MUST capture hot-patch activity automatically from the RCU epoch manager, rollback journal, and frame migrator through a dependency-free runtime event bus; these events MUST be redacted and MUST NOT claim privileged MAP_JIT/PEP 667/TOCTOU behavior. Telemetry MUST support path-redacted baseline persistence and comparison outside the workspace, and MUST report cache-prune and codegen-fragment counters in its snapshot.
- **9.19** The release gate MUST additionally verify cargo formatting/docs, dependency and package metadata, Markdown link integrity, benchmark regression, and release metadata, in a defined order after the stages in 9.14. It MUST support optional parallel fuzz seeds that preserve deterministic report order and a shared warm dependency cache. CI configuration MUST run the full gate on clean worktrees and publish maturin-built native wheels with SBOMs; release-only signing and trusted publishing MUST be declared but MUST NOT be claimed as executed locally.
- **9.20** A requested backend whose runtime is not installed MUST be named as a requirement failure before any case runs — never recorded as a boundary skip, and never surfaced as a mismatch between a value and a dependency — because a job that reports green while checking nothing is the failure this stage exists to prevent (11.67). The release gate MUST include a `hard-frames-parity` stage after the core pytest suites and before bounded fuzzing. It MUST run the JIT/WASM/hard-frame suites and the three-backend parity seeds `1`, `42`, `9999`, and `2026` as separately reported checks; any mismatch, harness error, or suite failure MUST block the gate. The parity runner MUST be injectable so verification tests never compile native code.
- **9.21** The repository MUST provide research frames H–K without adding WASM or JIT behavior: `compiler.formal` (bounded symbolic execution, bounded relational refinement, infeasible-path witnesses), `compiler.termination` (declared structural/lexicographic variants, syntactic loop-bound certificates, deterministic resource-fuel contracts), `runtime.hard_state` (declared points-to/alias over-approximation, total live-state schema migration with rollback, quarantined deterministic replay), and `tools.adversarial` (deterministic grammar-bounded case generation, mutation-score gate, spec-oracle report). Every result MUST be bounded and MUST report bound exhaustion, timeouts, or `Unknown` as structured `E001`–`E008` diagnostics; no frame MAY claim an undecidable property unconditionally. `MAP_JIT`, raw-FFI, and PEP 667 dynamic-frame paths MUST remain explicit boundaries. The release gate MUST include a `research-frames` stage after `hard-frames-parity` and before bounded fuzzing that runs the H–K focused suites plus an injectable, in-process spec-oracle check; a missing or failed check MUST block the gate.
- **9.22** The language server MUST publish every syntax error recovered from one document together with the front-end check diagnostics in a single `publishDiagnostics` notification on open, change, and save. Internal spans remain Python character offsets; LSP boundaries MUST translate incoming UTF-16 `Position` values to character offsets and outgoing ranges to UTF-16 code units. See 10.40.
- **9.23** A shared front-end pass MUST warn once when a `return` is followed by a statement or tail expression in the same block. The warning message MUST be `unreachable code after return at line:col`. This is a warning, not a rejection. See 8.23.9.
- **9.24** Static error checking MUST be a merge gate, not a declared dependency: every commit MUST pass `ruff check .`, `ruff format --check .` and `pylint -E .`, and the last MUST be wired into `tools/finish.py`, `make check` and CI with a drift test for each list. `pylint` MUST run error and fatal messages only — no convention, refactor or warning class, and no repository-wide `disable` list — because ruff is the style authority and a switch that silences a class repo-wide is a policy nobody executes. Attributes that exist only at run time MUST be declared by name in `generated-members` — never through a wildcard that also hides a typo in the same subtree — and elsewhere suppressed inside the one function that needs it with the reason stated. See 11.66.

**Acceptance criteria**

- A command-line interface exists.
- The Quick Start is validated.
- An examples directory exists.
- LSP tests cover multiple recovered syntax diagnostics and UTF-16 positions in both directions.
- A flow-diagnostics test covers the unreachable-after-return warning.
- The test suite status recorded in Section 12 is the authoritative source; `README.md` MUST be updated to match Section 12 before a conformance claim is made.

## 10. Known Limitations

This section is normative. Each entry MUST reference the requirement or platform difference it qualifies.

- **10.1** Integer overflow differs across backends. See 8.1.4.
- **10.2** Async is Experimental. Native futures are Send-aware and may be awaited across threads when their captured values are Send; non-Send captures are rejected at Rust compile time. See 8.2.3.
- **10.3** Box patterns are supported only by the Python backend; the native backend refuses them before invoking the compiler (8.3.2). See 8.3.
- **10.4** Payload enum slices are supported by both backends; native lowers one slice arm with a wildcard fallback and refuses a second slice arm or a guard on that arm (8.4.3). A payload that carries sibling fields alongside the sliced one is also lowered: the slice argument is bound to a temporary and the arm body becomes a nested `as_slice()` match, so the sibling bindings stay visible in the body. `[first, .., last]` is supported through the same seam. Native payload enums remain internal. See 8.4 and 10.146.
- **10.5** Native `Result::and_then` and `Result::or_else` use `PyErr` continuations. See 8.5.4.
- **10.6 (Retired in v0.3.7).** `Option::map` and `Result::map` are supported through type-aware receiver dispatch. See 5.7.
- **10.7 (Retired in v0.4.0).** `while let PATTERN = EXPR` is supported in both backends. See 6.5 and 8.23.1.
- **10.8** Native async `impl` methods with `&self` and `&mut self` receivers are supported. `&mut self` uses an atomic borrow guard, copied mutable fields, and commit-on-success; overlapping calls are rejected. By-value receivers are Deferred; bare `self` use and non-`Clone` fields are not supported. See 6.4.
- **10.9 (Retired in v0.2.5).** The transitional `usize`/`isize` behavior is retired; implementations use distinct pointer-sized types and explicit casts. See 2.4.5.
- **10.10 (Retired in v0.3.3).** Additional fixed-width integer types are specified in 2.5 and implemented in scope of M4-remaining. See 2.5 and 8.1.
- **10.11 (Retired in v0.3.3).** Python backend `as` conversion behavior for additional integer types is specified in 8.1 and 10.26. See 2.5 and 2.7.
- **10.12 (Retired in v0.4.0).** The restriction to `if let Some(binding) = expr` is lifted: the builtin `Some`, `None`, `Ok`, and `Err` patterns are supported in both statement and expression positions. Other if-let pattern forms still raise a translation error. See 5.4.
- **10.13** `String::parse` failure behaviour differs across backends. See 8.7.
- **10.14** Negative `String::repeat` counts and out-of-range `Vec::rotate_*` / `Vec::swap` arguments raise in the Python backend and panic natively. See 8.8.
- **10.15** Non-exhaustive match produces a translation-time warning in the Python backend and a `RustCompileError` in the native backend. See 8.9.
- **10.16** `PatConst` lowers to a constant path in both backends. `PatMacro` is parsed for tooling but rejected with shared `E007` by both backends; arbitrary macro token streams are not emitted. See 4.1.1 and 8.23.4.
- **10.17** `Result::is_ok`, `Result::is_err`, and `Result::map_err` are Platform-defined. See 8.5.5.
- **10.18** `Option::ok_or` and `Option::ok_or_else` are Platform-defined. See 8.5.6.
- **10.19** No platform difference may be removed from this section without a corresponding SPEC version increase. See 11.1.
- **10.20** Native `HashMap::get_mut` returns a copied `Option<V>` at the Python boundary; the copy cannot mutate the input dictionary. See 8.10.2.
- **10.21** M3-remaining extends the collection targets in 7.2.6–7.2.8. Native and Python support for `BTreeMap`, `HashSet`, extended entry methods, nested HashMap depth-1 values, and collection `get_mut` semantics is implemented for those types. Deeper nesting and unsupported type combinations remain Deferred. See 10.25 and 10.27.
- **10.22** Multiple self-recursive calls are accepted when each strictly decreases an argument under a lower-bound guard in scope at that call site; an `E002` points at the offending call rather than the function header. Guards from an enclosing scope are not visible inside a nested function or closure body, whose self-calls must be proved from guards inside that body. The program-level checker verifies strongly connected components in dependency order, so a call to a function whose own `#[terminates]` proof already succeeded is accepted; a call to a function without a successful proof is rejected with `E002` as outside the proof subset. Mutually recursive cycles with a common decreasing measure are accepted per 10.99; they are not Deferred. Termination proofs for loops with `break`, complex arithmetic, `while let`, and async suspension remain Deferred. Such constructs are conservatively rejected in an annotated function when the checker cannot prove termination.
- **10.23** Cyclic includes are rejected. A simple `use path::To::Item;` and an inline `mod name { ... }` item block are supported in both backends; a semicolon-only `mod name;` loads no external file. Aliases, globs, external module files, and a full module resolver remain Deferred. See 9.2 and 8.23.1.
- **10.24** AST spans are best-effort; nodes with a single token have span equal to that token's span. See 2.4.7 and 9.3.
- **10.25** Nested `HashMap` value depth is 1 (e.g. `HashMap<K, HashMap<K2, V2>>` where `K2`/`V2` are supported). Deeper nesting is Deferred. See 7.2.6.
- **10.26** M4 Python-backend integer `as` casts apply Rust-like wrapping for fixed-width integer targets unless the source is a literal integer value outside the target range, in which case `OverflowError` is raised at the `as` boundary. `usize`/`isize` casts remain range-checked per 2.4.9 and 2.4.12. See 2.5 and 8.1.
- **10.27** Native backend support for `BTreeMap`, `HashSet`, extended entry methods, nested `HashMap` depth-1 values, and collection `get_mut` copy semantics is implemented for the types listed in 7.2.6–7.2.8. Deeper nesting and unsupported key/value combinations remain Deferred. See 7.2.6–7.2.8.
- **10.28** Float-to-integer `as` casts truncate toward zero in both backends; native saturates at the target bounds while the Python backend wraps the truncated value. See 8.1.5.
- **10.29** Integer-to-`char` `as` casts accept only `u8` natively (Rust restriction); the Python backend accepts Unicode scalar values and rejects surrogates and values above `0x10FFFF`. See 8.1.6.
- **10.30** `i64 as bool` is a truthiness conversion in the Python backend and a native compile error (Rust has no such cast). `bool as i64` is `0`/`1` in both backends. See 8.1.7.
- **10.31** `TranslateError` (E003) is raised only by the Python backend translation path, and the same code is declared by the c99, wasm and jit construct-refusal classes (`C99UnsupportedError`, `WasmUnsupportedError`, `JITUnsupportedError`), whose meaning is identical: the source is well formed and this lane cannot express it. Any class that declares a `code` is printed with it by `api/cli.py`. The native backend reports unsupported constructs as `UnsupportedNativePatternError` (E007) or `RustCompileError` (E004); there is no native E003 path. See 9.3.
- **10.32 (Retired in v0.4.0).** `String::from(...)` is lowered by both backends; `"...".to_string()` remains equivalent. See 7.2.2.
- **10.33 (Retired in v0.4.0).** The `vec![...]` macro is lowered by both backends to the shared array AST, including `vec![value; count]`. See 7.2.1.
- **10.34** The native reactor, its timers, and Unix fd readiness are runtime-internal. The language does not expose async timer or I/O primitives; `polyglot_sleep_ms` and `polyglot_readable` are helpers used by the runtime and tests. See 8.2.2.
- **10.35** The bundled `std:` modules are pure `.poly` and inherit the language subset in this specification. They do not add a package manager, arbitrary crate dependencies, or float math beyond the provided helpers. Only `std:` includes are deduplicated; ordinary includes still splice textually. See 9.2.
- **10.36** The experimental pillar modules (`backends/hotpatch.py`, `compiler/`, `proofs/`, `debug/`, `runtime/transmute.py`, and `runtime/hotpatch/`) are opt-in research foundations and are not part of the stable conformance surface. They confine patches to writable process GOT/PLT cells and owned executable pages or to quiescent/PEP 667 safe points, never patch foreign loaded executable text or a running frame's `f_code` mid-instruction, never rewind an opaque CPython/PyO3 stack, prove only within their documented interval/polynomial grammar, and deoptimise through a guard plus fallback rather than a nanosecond guarantee. The quantum subsystem adds real GOT/PLT, frame-local, reactor, RCU, and before-image journal primitives under those boundaries. They reuse the `E001`–`E008` diagnostics. See `docs/quantum_hotpatch.md` and `docs/experimental_pillars.md`.
- **10.37** The unified 10-pillar / 100-function surface is a capability registry (`runtime/capabilities.py`), not a claim that every requested mechanism is implementable. `runtime/capabilities.CAPABILITIES` classifies each function as `foundation`, `modelled`, or `rejected`; both backends expose the same 100 names through `capability_namespace()` and emit identical span-aware `E001`–`E008` diagnostics. Requests that require unstable interpreter internals, executable-text patching, privileged OS primitives, real accelerator dispatch, or cryptographic threshold signatures are uniformly rejected. The generated `native_pillars/` PyO3 scaffold is opt-in and is not part of `polyglot build`. See `docs/unified_pillars.md`.
- **10.38** The `std:fs` host seam is available only to trusted compilation paths, and the native `Err` payload is a `PyErr` rather than a language string. See 8.11.
- **10.39** Diagnostic fix hints are deterministic and local: an edit is emitted only when the replacement can be derived from the diagnostic itself (currently implicit `as` casts under `E001`). Other codes may carry an actionable message without a text edit, and no hint is produced when the correct fix cannot be determined. See 9.3.
- **10.40** The language server publishes every syntax error recovered from one document plus the front-end check diagnostics in one notification on `didOpen`, `didChange`, and `didSave`. Internal spans remain 0-based Python character offsets; outgoing ranges and incoming positions are converted to and from UTF-16 code units, so non-BMP text before a diagnostic does not shift the reported column. LSP 3.17 has no `publishDiagnosticsProvider` capability, so diagnostics are unsolicited notifications. See 9.3, 9.22, and 8.23.3.
- **10.41** The `HashMap` entry API supports `or_insert`, `or_insert_with`, `or_insert_with_key`, `and_modify`, `key`, `or_default`, and `insert`. Native `Entry::insert` is emulated with explicit `Occupied`/`Vacant` branches rather than calling `Entry::insert` directly. See 7.2.7 and 8.23.10.
- **10.42** The Zig backend is an experimental, opt-in execution mode outside the Python/native parity contract. It requires a Zig toolchain, lowers only the narrow subset in 8.12.9, produces a C-ABI shared library rather than an importable Python extension, truncates Python-boundary integers to 64 bits, parallelizes only a direct range loop without ordering or synchronization guarantees, and exposes only the named SIMD builtins. See 8.12.
- **10.43** `compiler/gleam_style/` is a pure-Python analysis layer outside the Python/native parity contract. It models total ADTs with exhaustive-match witnesses, bit-array pattern matching with checked bounds, and cross-target capability contracts. It does not generate native code, does not require a Gleam or BEAM toolchain, and does not provide real Gleam compilation. See 8.13 and `docs/gleam_style.md`.
- **10.44** `runtime/actor_otp/` is a deterministic, pure-Python runtime model outside the Python/native parity contract. It provides share-nothing actors, OTP supervision strategies with restart budgets, and let-it-crash fault reports with bounded telemetry. It does not spawn OS threads, does not provide real BEAM/OTP semantics, and does not replace the `distributed/` actor runtime. See 8.15 and `docs/actor_otp.md`.
- **10.45** `compiler/mojo_bridge/` is a pure-Python analysis layer outside the Python/native parity contract. It models value/origin lifetimes, contiguous buffer layouts with SIMD lane analysis, an honest MLIR availability probe, and CPython interop with a PEP 667 hot-loop guard. It does not generate native code, does not invoke MLIR/GPU toolchains, and does not provide real Mojo compilation. See 8.14 and `docs/mojo_bridge.md`.
- **10.46** Ownership checking is a bounded syntactic pass, not a borrow checker. It tracks direct local bindings with a statically known type, follows straight-line blocks, `if`/`else`, `if let`, `match` arms and loop bodies, treats a diverging branch as unreachable, and stops at constructs it does not model instead of guessing. It adds no lifetime or borrow tracking: partial field moves, moves through references, `RefCell`-style interior mutability and unmodelled method semantics stay out of scope, and the three consequences for what `E009` can and cannot see are stated in 10.55. See 8.16.

- **10.47** The cluster frontier is a single-process model. Membership, leases, and codecs live in memory; there is no socket layer, gossip, or persistence, and no claim of multi-host location transparency. See 8.17.
- **10.48** The DST harness models time, ordering, and six I/O/network faults over a list of operations. It has no thread preemption model, no address-space simulation, and no durable disk; the minimiser is chunk-based and not a proof of 1-minimality. See 8.18.
- **10.49** The macro engine proves hygiene, typed splicing, and opcode parity on a miniature AST with three naive emitters. It does not parse surface syntax and does not know the real backend IRs, so it is not a claim that the three compilers agree on everything. See 8.19.
- **10.50** The IPC arena is single-host with fixed-size byte slots and a per-process holder table. It does not claim lock-free multi-threaded safety, Arrow awareness, or tensor transport; `push` copies once, while `pop` is zero-copy. See 8.20.
- **10.51** Stage 2 of the bootstrap is the same Python implementation driven from printed IR, and the Zig demonstration emitter handles only return-only functions. What is verified is canonicality and digest stability, not machine-code self-hosting. See 8.21.
- **10.52** The Zig intrinsics are a bounded model of hardware operations, not a portable integer library: operand widths come from the inferred polyglot type (an unannotated identifier is `i64`, and `usize`/`isize` are 64-bit), so a program that relies on a width the backend cannot infer is rejected rather than guessed. `sizeof!` reports `@sizeOf`, which rounds the backing integer up to its ABI alignment, so an exact layout claim MUST use `bitsizeof!`. `#[unchecked]` removes Zig's runtime safety checks for one function body; it does not prove the arithmetic is in range, and it does not disable the emitted `std.debug.assert` bounds guards. See 8.12.15–8.12.18.
- **10.53** The second batch of Zig intrinsics keeps the same width model as 10.52 and adds four more limits. Overflow is reported, not avoided: `add_with_overflow!` and friends only answer whether the operand type overflowed, so a caller that wants a guarantee must still branch on the flag or use the saturating operators. Rotate counts are converted with `@intCast`, so a negative or over-wide count traps instead of wrapping the way a hand-written shift might. `int_from_float!` truncates toward zero and does not range-check; an out-of-range float is undefined behaviour in ReleaseFast, and a 64-bit integer converted with `float_from_int!` may lose precision, because the target is fixed at `f64`. `memcpy_bytes!` shares one `count` between the two views but does not detect overlap, and `Simd::reduce_and`/`or`/`xor` are bitwise, so they are not defined for float lanes. `offsetof!` is deliberately not provided: `@offsetOf` reports byte offsets, so every field of a packed struct reports `0`, and a plain struct's fields may be reordered by Zig, which would make the answer a layout claim this backend cannot honour. See 8.12.19-8.12.23.

- **10.54** Runtime failure reporting is a located-guard contract, not an exception-mapping layer. Only the operations listed in 2.9.1 are guarded. The Python backend guards both out-of-bounds index reads and out-of-bounds assignment through an index (`v[i] = x`, including compound assignment), reporting the index token's line and column. The native backend still emits Rust indexing for assignment, so an out-of-range assignment panics instead of producing a located `RuntimeFailure`; the native backend also leaves division and remainder by zero to Rust. The Zig backend guards integer division and remainder, `panic!`, and `assert!`, and prints the same first line and the same `at: line N, column M` line as the Python backend; it does not guard indexing, because `[*]T` has no length and the release build disables Zig's safety check, so an out-of-range read segfaults instead of reporting. A Zig failure terminates the process, so it cannot be caught by the caller and does not participate in the Python/native parity contract beyond those two printed lines. Non-exhaustive `match` diagnostics keep their existing `RuntimeError` shape and are not covered by 2.9. See 2.9 and 8.23.5.
- **10.55** The `drop`/borrow model is a bounded flow-sensitive pass, not a region-inference borrow checker. Three limits follow from that. First, "owned" is decided syntactically: a binding is owned when its declared type is non-`Copy`, or when it is initialized from a value the pass can prove owned (a string/array/struct/enum literal, or a call whose declared return type is known and non-`Copy`). A call whose return type the pass does not know is treated as non-owning, which loses an `E009` rather than inventing one; `stdlib/random.poly` depends on that, because `_wadd` returns a `u64` and treating every call as owning reported a move on the accumulator. Second, borrow death is approximated by the holder's last read line inside the current function. A borrow that escapes into a returned value, a struct field, a closure, or a value stored through a reference is outside the model, so a program that keeps a borrow alive beyond the analysed function may be accepted. Third, the loop fixpoint joins entry and tail states only; a value that is moved on one iteration but reacquired on the next through a path the join cannot see is reported conservatively. Aliasing is not tracked: two references to the same value are not analysed for `&mut` exclusivity, so the pass does not implement Rust's `E0499` rules. `RefCell`-style interior mutability, partial field moves, and moves through references stay out of scope (10.46), and `E009` coverage is therefore not a completeness guarantee. See 8.16.
- **10.56** The Rust ergonomics packages (8.22) produce plans, not code, and five limits follow. First, they do not solve traits: `rste_impl_plan` checks the orphan rule, duplicate impls, and blanket-versus-concrete overlap against an explicit exclusion list, but it does not evaluate associated-type equality, lifetime bounds, or auto-trait leakage, so a plan it accepts can still be rejected by rustc. Second, "disjoint" means disjoint by argument: `rste_fast_path` trusts the caller's `covers` lists rather than inferring coverage, and `rsbe_split_fields`/`rsbe_split_windows` prove disjointness for distinct fields and non-overlapping ranges only, not for projections, nested collections, or overlapping sub-slices with different element types. Third, `rsbe_arena_simulate` exercises the epoch protocol in Python; it is evidence for the algorithm, not for the emitted Rust, which is still `unsafe`-free but unverified by this test. Fourth, `rsai_retry_plan`, `rsai_deadline_plan`, and `rsai_cancel_scope` are schedules and invariants, not measurements: no number in them is a latency or throughput claim, and a cancellation during an attempt is safe only when that attempt is idempotent, which the plan states rather than proves. Fifth, `rsai_gil_plan` models the discipline `allow_threads` requires and refuses Python-object operations inside a released region, but it does not detect a data race that a caller introduces some other way, and the conversion tables in `rsai_convert_result`/`rsai_convert_enum` are closed sets that must be extended deliberately. Nothing here generates Rust source or invokes Cargo, so `cargo check` and `cargo clippy` do not cover these plans; the coverage is the three test modules in 8.22. See 8.22.
- **10.56.1** `rsg_gil_state_detach_attach(events)` models `Python::detach` as a release and `Python::attach` as an acquisition without changing the state machine in `rsg_gil_state`; it returns the same transition data plus `detach_count`, `attach_count` and `detach_attach_supported`. It is a state model only: no thread is started and no CPython call is made.
- **10.56.2** `rsg_gil_transition_graph()` returns the two legal edges, `held -> released` through `allow_threads`/`release`/`detach` and `released -> held` through `with_gil`/`acquire`/`attach`, with `start="held"` and `balanced_end="held"`. The graph is static documentation data, not a runtime transition checker.
- **10.56.3** `rsg_gil_nesting_check(code)` rejects a nested `allow_threads` call, or a `with_gil` call inside an `allow_threads` closure, with `E007`. Detection is lexical over balanced braces; it does not resolve macros or closures built in another crate.
- **10.56.4** `rsg_borrow_snapshot_batch(borrowed, rust_type=...)` snapshots a de-duplicated name list in one call and returns the concatenated code, per-name snapshots, and the `source -> __gil_owned_<name>` mapping. Each element must be a `Bound<...>` type; a non-`Bound` type is `E001`.
- **10.56.5** `rsg_owned_handle_batch(owned, owned_types)` requires a declared `Py<T>` type for every name, emits one `clone_ref(py)` binding per name, and returns the `name -> __gil_move_<name>` mapping. The type check is a prefix/suffix check, not a full Rust type judgement; a missing declaration is `E003`.
- **10.56.6** `rsg_borrow_to_owned(name, rust_type)` accepts `Bound<'py, T>`, `&T`, `&mut T` and an explicitly named lifetime form of either reference, and emits a clone into an owned binding. The lifetime is parsed syntactically and is not checked against surrounding scopes.
- **10.56.7** `rsg_ref_count_audit(code)` scans balanced Rust text for `<target>.clone_ref(` and `drop(<target>)`, reports line numbers, clone and drop counts, and a net delta. It is a lexical audit: a call inside a comment or string is still counted, and no runtime refcount is observed.
- **10.56.8** `rsg_raii_guard_from_map(guards)` builds guards from a `name -> {kind, acquire, release}` mapping after `rsg_guard_release_map` validation. A missing `acquire` gets a deterministic kind-specific default; release order is the reverse lexical order of the names. The returned code is a snippet, not a compiled scope.
- **10.56.9** `rsg_drop_order_multi(scopes)` models nested block scopes: each scope drops its names in reverse declaration order, and the inner scope is emitted before the enclosing scope. It covers explicit scope lists only; control-flow exits that skip a scope are not modelled.
- **10.56.10** `rsg_resource_cleanup_plan(resources)` emits the guard construction, the reverse cleanup order, and an `impl Drop for __PolyglotCleanup` skeleton for locks, handles, buffers and Python handles. `skeleton_only=True` is deliberate: the skeleton is not compiled or type-checked by this module.
- **10.56.11** `rsg_async_send_check_extended(body, captures=None, forbidden_types=())` adds `Rc`, `Cell`, `RefCell`, `*const`, `*mut` and caller-supplied type names to the async rejection set and raises `E007` on a hit. Detection is textual; a type hidden behind an alias is visible only if the caller lists the alias in `forbidden_types`.
- **10.56.12** `rsg_async_lifetime_check(body)` rejects explicitly named non-`'static` reference lifetimes, including `&'a T`, `&'a mut T` and `&mut 'a T`, with `E007`. Elided lifetimes and lifetimes introduced by macro expansion are outside the scan.
- **10.56.13** `rsg_async_capture_plan(captures)` emits a deterministic plan for `value`, `clone` and `ref` captures, sorted by name, with `send` and `requires_static` annotations. A `ref` capture is reported as non-`Send`; the plan does not perform closure conversion or prove the resulting future is `'static`.
- **10.56.14** `rsg_gil_contention_simulate(threads, releases, work_per_thread)` extends the contention model with fixed work per thread and computes handoffs, total work, per-thread wait, throughput and fairness. Every output is arithmetic over the inputs, not a measurement or a scheduler simulation.
- **10.56.15** `rsg_gil_release_cost_model(code)` counts `allow_threads`, `Python::detach`, `clone_ref` and `clone` calls and prices them in relative ticks. The weights are documentation constants, not calibrated timings.
- **10.56.16** `rsg_gil_hold_time_estimate(code)` counts Python API lines outside an `allow_threads` region and assigns fixed ticks per API call and per held line. It is a lexical estimate; it does not know how long a Python call actually takes.
- **10.56.17** `rsg_gil_plan_validate(plan)` checks that every snapshot carries a well-formed `drop(__gil_owned_<name>)` or `drop(__gil_move_<name>)` line, that snapshot names are unique, that the result type is valid, and that the plan code passes a non-strict ownership audit. A mismatch is `E003`; a borrowed reference in the released region is `E007`.
- **10.56.18** `rsg_gil_plan_compile_check(plan)` validates the plan, appends its drop lines, and runs a balanced-delimiter and explicit-`py.` marker check. `cargo_available` reports whether Cargo exists, but the check remains regex-based: this module does not create a Cargo project or claim that Cargo accepted the snippet.
- **10.56.19** `rsg_gil_audit_report(code)` runs `rsg_ownership_audit` in non-strict mode and returns line-numbered findings with the matched pattern and a suggested fix. The report is advisory; it does not edit the source.
- **10.56.20** `rsg_gil_docs_example()` returns a deterministic, docstring-ready PyO3 function built from `rsg_gil_plan` with a borrowed snapshot and matching drop. It is an illustration, not a compiled example or a claim that every PyO3 signature is covered.

- **10.57** The host interpreter floor is 3.10 (9.9) and the CPython path is tested rather than asserted: `core_only` gives 449 passed, 21 skipped on 3.10.12, 3.11, 3.12 and 3.13, and the full fast lane runs on 3.14.8, so the floor is the floor for the front end, not for the whole suite. The CI `compat` job covers 3.11–3.13 on the same `core_only` selection, and the native backend is built per interpreter — its cache key carries the ABI tag, because a PyO3 extension linked against one interpreter fails to import on another (`undefined symbol`).
- **10.58** Backend parity is a claim about the shared front end, not a guarantee that both backends accept every program the other accepts. Given the same source, the move pass decides `E009` once, before either backend runs (8.16.2), so the two backends cannot disagree about it. Everything a backend decides on its own is outside that claim: `rustc` can reject a program this front end accepted (`E004`/`E007`), and the Python backend can run a program the native backend refuses to compile. A program that passes on one backend is therefore evidence for that backend, not for parity; only the diagnostics of the shared front end are parity-tested.
- **10.59** The bounded expansion batch in 8.23 is deliberately narrow. Type aliases are lowered structurally and alias generics are parsed but not instantiated. A `use` declaration is one path, an inline `mod` is a same-file item block, and no external module file is resolved. Labelled `break`/`continue` lowers in Python through flags and does not add a new value-carrying form. Only `#[inline]`, `#[cold]`, `#[must_use]` on `Result`-returning functions, validated `#[repr(transparent)]`, and concrete `#[repr(C)]` are emitted natively; other attributes remain metadata. Native `&Vec<T>` exports take an owned `Vec<T>` at the PyO3 boundary and forward to an internal slice. Literal comparison folding does not propagate constants through bindings, calls, or arithmetic. The unreachable-after-return check is a warning, not a rejection. See 8.23.
- **10.60** The language server MUST advertise `codeActionProvider` with the kinds `quickfix` and `refactor.extract` and answer `textDocument/codeAction` from one handler. A `quickfix` action MUST carry the same `fix_hint` edits the CLI publishes as `--error-format json`, offered only when the requested range overlaps that diagnostic's own range; a hint without edits is not an action. A `refactor.extract` action MUST be offered only when the selection covers whole lines inside a block, the block declares every name it uses, it contains no `return`/`break`/`continue`, its last line is a statement, and the edited document still validates with no diagnostics; otherwise no action is returned rather than a broken edit. `context.only` prefixes are honoured. See 10.40 and 8.23.3.
- **10.67** `docs/cheatsheet.md` MUST be linked from the README, MUST document every public error code `E001`–`E009`, and every `polyglot` block in it MUST either run as a whole file through `polyglot run` or state in its own comment what second file it needs. The test suite MUST execute the runnable blocks rather than inspecting the text. See 11.26 and 12.
- **10.68** Every file in `examples/` MUST pass the example runner (compile and run on the Python backend, Zig-only files excepted) and MUST carry comments explaining what it demonstrates. Comments MUST NOT change behaviour or output: `hello.poly` prints exactly `5`. See 12.6.
- **10.69** `polyglot docs --serve` MUST serve the docs directory with the standard library `http.server` bound to `127.0.0.1` by default, MUST accept `--port 0` and print the bound URL, and MUST NOT serve anything outside the docs directory: a request containing `..` is refused. The command MUST NOT fetch anything external to render a page. See 10.67.
- **10.70** `polyglot upgrade` MUST read the current version from `pyproject.toml`, ask the package index at most once with a bounded timeout, and print either the exact `pip install -U` command or an offline message. It MUST NOT install, upgrade, or modify the environment, and an unreachable index MUST be a clear message with exit code 0, not a traceback. See 10.20.
- **10.71** `polyglot rename <old> <new>` MUST rewrite every lexical occurrence of one identifier across every `.poly` file under the target root, using the lexer's token positions so that comments and string contents are never rewritten. It MUST refuse when `old` is not an identifier (a keyword, for example), when `new` is not a valid identifier, or when `new` already appears in the file being rewritten unless `--force` is given, and `--check` MUST report the occurrence count without writing. It is a lexical rename over one token stream per file, not a scope-aware one: same-named bindings in unrelated scopes move together. See 10.40 and 10.61.
- **10.72** `polyglot lint` MUST report two kinds of dead code — a `let` binding whose name is never read in its function, and a function never called from another function — and MUST NOT report `main`, `pub` functions, `#[no_mangle]` functions, bindings whose name starts with `_`, or a call that only appears inside the function itself. It MUST also suggest `#[inline]` when a function's AST node count is at or below the cost threshold and another function calls it at least twice, and MUST NOT suggest it when the attribute is already present. Warnings go to stderr and the exit code stays 0; the cost is a node count, not an instruction count, and `--no-inline` / `--inline-only` select the halves. See 10.12 and 10.71.
- **10.73** `polyglot hoist` MUST find `let` declarations in a loop body's first level whose value cannot vary across iterations — a literal, a name, a field or index read, a pure arithmetic or bit operation, or a negation over those — and MUST NOT hoist a value that mentions the loop variable or a name assigned inside the loop, or a call. `--apply` MUST rewrite the file by moving the declaration text above the loop header, `--check` MUST exit 1 when a hoist exists, and the rewritten file MUST still parse. See 10.12.
- **10.74** `polyglot why` MUST print the standard five-line diagnostic for the file first and then, for `E001` only, a three-step explanation reconstructed from the diagnostic's found/expected types and the AST around the reported line: what the annotation asks for, what shape the initialiser has, and why the two types do not unify. It MUST state in its own output that the checker does not record its unification steps, and MUST NOT present the reconstruction as a recorded trace. For any other code it MUST say that only `E001` has a reconstructed trace. Exit code 1. See 10.40.
- **10.75** `polyglot profile` MUST compile outside the measurement and profile only `main()` and its callees, report a table with calls, self time and inclusive time per function, and label generated program functions apart from the translator's runtime helpers. It MUST state in its own output that instrumentation overhead is included and that the numbers are host timings, not a benchmark. See 10.63.
- **10.76** `polyglot diff <before> <after>` MUST compare declarations by shape — parameter types, return type, modifiers, attributes, struct fields, enum variants, constant values, impl trait, body structure — and MUST NOT report line, column, or formatting differences. A body comparison MAY report a node-count delta or an equal count with a different structure, and MUST NOT claim to describe the new behaviour. See 10.71.
- **10.77** `polyglot test --generate` MUST derive boundary-value cases from each function's parameter types, varying one parameter at a time against a default call, and check that the call returns, returns the declared type, and repeats its value on a second default call. It MUST NOT claim correctness, because the file contains no oracle, and it MUST skip functions containing a loop or calling themselves rather than relying on a wall-clock timeout. Exit code 1 when a case fails. See 10.12.
- **10.78** `polyglot migrate` MUST select rewrite rules by source and target version, apply them in order, and re-parse and re-check the result after each rule; a rewrite that does not compile MUST be dropped and reported rather than written. `--check` exits 1 when changes are pending, `--dry-run` prints without writing, and `--list` prints the rule set. See 10.71.
- **10.79** `polyglot parity <file>` MUST run the file on the Python and native backends and compare stdout, exit status, the error code, and `main()`'s value. A missing toolchain MUST be reported as unavailable with exit code 2 and MUST NOT be treated as a mismatch. A one-sided error code MUST be explained as a backend-coverage limit rather than a silent difference, and identical codes with different output MUST be called a parity bug. See 10.76.
- **10.80** The language server MUST answer `textDocument/codeLens` with, for every top-level function and every `impl` method, a caller count computed over other functions, excluding the function itself, and — when any `#[test]` function calls it or it carries `#[test]` — a test count. The lens MUST be resolvable through `codeLens/resolve` to a title; the server MUST NOT claim an executable command, because no `workspace/executeCommand` handler exists. Counting is name-level and two same-named methods share a count. See 10.65.
- **10.81** `assert_type::<T>(expr)` MUST be checked at compile time against the expression's inferred type, MUST fail with `E001` when the types differ or the type cannot be inferred, and MUST produce no runtime value and no runtime cost. The diagnostic MUST name the found and expected types and MUST NOT reuse the cast hint, because a cast is not the fix for a wrong assertion. See 2.9 and 10.74.
- **10.82** `polyglot check --beginner` MUST print the standard diagnostic block unchanged and then add a plain-language paragraph that names the kind of mistake. It MUST keep the machine-readable text, MUST NOT claim that a cast or guard is the fix, and MUST say so when no plain-language text exists for a code. Without the flag, `check` output MUST be byte-identical to the previous behaviour. See 10.40.
- **10.83** `polyglot debug <file>` MUST provide a REPL debugger with function-level breakpoints, `locals`, `print <name>`, `step`, `continue`, `where`, and `quit`. It MUST state that breakpoints are function-level because generated code carries no source line numbers, and MUST NOT evaluate arbitrary expressions inside a live frame: inspection is by name. See 10.61.
- **10.84** `polyglot docs --generate PATH --out FILE` MUST document each declaration from the contiguous `///` block immediately above it, MUST end a block at a blank line, MUST rebuild the signature from the AST rather than repeating the doc text, and MUST list undocumented public items separately instead of silently omitting them. Blocks that are not attached to a declaration are not documentation. See 10.44.
- **10.85** `tools/perf_regression.py` MUST compare the median of repeated runs of a fixed workload against `tools/perf-baseline.json` and MUST fail when the ratio exceeds the tolerance (1.35 by default). `--record` MUST write a baseline carrying the workload, the host description and the version; `--show` MUST print both numbers. It MUST NOT be presented as a cross-machine benchmark, and its numbers are informational in the sense of 10.63.
- **10.86** Diagnostic prose MUST be extracted into `i18n/<lang>.yaml` with one entry per explainer field plus one per plain-language paragraph, `polyglot explain --lang` and `polyglot check --beginner --lang` MUST read from it, and an unknown language MUST exit 2 listing the available ones. A translation MUST cover prose only: the wrong/fixed code samples and the inline compiler messages stay English, and the output MUST say so. The `en` catalog MUST be generated from the source strings and a test MUST check that every code has a title, meaning and tip in every catalog. See 10.40 and 10.82.
- **10.120** The shipped default message language MUST be `en`, resolved in the order explicit `--lang`, then `POLYGLOT_LANG`, then the built-in default; `zh-Hant` MUST be reachable as an explicit choice and stays the hand-written catalog rather than a generated one. `en` is the default because it is the language most readers of a young compiler arrive with, and its catalog doubles as the generated source of truth (`tools/extract_i18n.py`). Eight catalogs ship in `i18n/*.yaml` (`en`, `es`, `hi`, `ja`, `ru`, `yue`, `zh-Hans`, `zh-Hant`), each carrying every key across `E001`–`E019` (title, meaning, tip, plain-language paragraph, and CLI labels). Common spellings and locale tags (`zh`, `zh-TW`, `zh-HK`, `zh-Hant-TW`, `zhtw`, `tc`, `繁體`, `繁體中文`, `traditional`; `zh-CN`, `zh-SG`, `zh-Hans-CN`, `zhcn`, `sc`, `简体`, `简体中文`, `simplified`; `cantonese`, `yue-HK`, `粵語`, `廣東話`; `en-US`, `en-GB`, `english`; `hi-IN`, `hindi`, `हिन्दी`; `es-ES`, `es-419`, `es-MX`, `spanish`, `español`; `ru-RU`, `russian`, `русский`; `ja-JP`, `jp`, `japanese`, `日本語`) MUST alias onto their catalog stems; an unknown name MUST still exit 2 listing the available catalogs, and the labels around an explainer MUST come from the catalog rather than being hard-coded English. The printed diagnostic block follows the same resolution through the printing boundary described in 8.23.13, so no flag means English and `--lang zh-Hant` means the Chinese frame; the language server's diagnostics, `--json` payloads and in-process exception messages stay English either way, and 10.120 MUST NOT be read as claiming those are translated. See 10.86.
- **10.121** In the C99 backend a struct parameter whose fields own no buffer (scalars and a borrowed `String`) crosses by value as the `pg_<Name>` typedef; the callee reads fields directly and no exit drop is emitted because nothing in the value needs releasing. A struct parameter with a `Vec` field, and any struct return, are refused by name: a by-value copy would duplicate a buffer pointer, and and a struct return transfers ownership only through 10.122. See 10.118 and 10.119.
- **10.122** A struct may also be returned by value when its fields own a buffer: the generated `__poly_drop_<Name>` releases each owning field in declaration order (nested structs recurse), the callee moves the returned local out of its frame instead of dropping it, and the caller's `let` owns the result and drops it at scope exit. Building a struct field from an existing owned local (`Bag { xs: xs }`) is refused by name because the copy and the original would both release one buffer; the field must be built in place. A struct parameter still may not carry an owning field (10.121). See 10.118.
- **10.123** A tagged-union variant MAY carry several scalar payload fields. The union member for such a variant is an anonymous `struct { t0 f0; t1 f1; }`, construction and destructuring take one argument per field in order, an arity mismatch is refused by name on both sides, and the variant's drop arms release each field that owns a buffer. A `Vec` field is allowed only in a single-field variant; aggregate (`struct`) payloads stay refused. See 10.63.
- **10.124** In the C99 backend `Vec::is_empty()` lowers to a length comparison on the receiver (pointer or value, as the borrow kind dictates), and `Vec::contains(x)` calls one generated `<vec>_contains` helper per element instantiation: `==` for `i64`, `bool` and `f64`, `strcmp` for a borrowed `String` element. Both work on a borrowed receiver. Methods without a lowering stay refused by name; `pop`, `first` and `last` are claimed in 10.125. See 10.117.
- **10.125** `Vec::pop()`, `Vec::first()` and `Vec::last()` return `Option<T>`: `pop` removes the last element through a mutable receiver, `first` and `last` read the ends through a const receiver without removing anything, and an empty vector yields `None` on all three. Each instantiation generates one `<vec>_pop`, `<vec>_first` and `<vec>_last` helper after the `Option` typedefs, the calls take no arguments, `pop` on a borrowed `Vec` is refused by name, and an element type with no `Option` payload mapping is refused rather than guessed. See 10.117.
- **10.126** A `Some(_)`, `Ok(_)`, `Err(_)` or enum-variant `(_)` payload pattern MUST match without binding a name: the tag test is the same as the named form, the payload slot is not read, and the unnamed payload keeps whatever ownership the discriminant already carries. A payload pattern that is neither a name nor `_` stays refused by name on this backend. See 10.123 and 10.125.
- **10.127** `Vec::get(i)` returns `Option<T>` and never reads outside the buffer: an index below zero or at or past `len` yields `None`, a hit yields `Some(element)`. The helper is generated per element instantiation next to the `pop`/`first`/`last` helpers and accepts a borrowed receiver; more or fewer than one argument is refused by name. See 10.125.
- **10.128** When a CLI command's standard output is closed early (for example `polyglot explain E001 | head`), the process MUST exit 141 without printing a traceback or a failure message, because the command completed and the reader stopped reading; a real error raised elsewhere MUST still go through the normal error path and its exit status.
- **10.129** A `let` struct pattern (`let Pt { x, y, .. } = p;`) in the C99 backend materialises the value into one temporary and copies each bound scalar or borrowed-`String` field into its own local. A field that owns a buffer is refused by name because the shallow copy would duplicate the pointer; nested patterns are refused. Tuple patterns stay a C99 platform exemption: the backend lowers no tuple value, so a tuple destructuring let reports the existing unsupported-construct message. See 10.100 and 10.121.
- **10.130** `textDocument/foldingRange` MUST return one region per brace-delimited block and one per consecutive `//` comment run, computed by a line scan over the parsed document. The ranges are conservative: a brace inside a string literal may mis-group, but no fold may claim a block that does not close. Other LSP editing features (rename, signature help, formatting, inlay hints) stay outside this contract until their resolution rules are specified.
- **10.131** In the C99 backend, `Option::<T>::is_some()`, `is_none()`, `unwrap_or(default)`, `Result::<T, E>::is_ok()`, `is_err()`, and `unwrap_or(default)` lower over the tagged struct: the predicates compare `tag` against the option/result variant constant, and `unwrap_or` selects the success payload or the supplied default through a tag test. `map` and `unwrap_or_else` stay unsupported because they call a closure; payload types remain restricted to the scalar/`String` set accepted by 10.107, and a `Vec` payload is not marshalled by these methods.
- **10.132** `Vec::swap(i, j)` is a statement in the C99 backend and lowers to a per-element helper that exchanges the two slots. The helper checks both indices against `len` and calls `abort()` when either is out of range, so the process dies instead of touching memory outside the buffer; unlike the Python backend it emits no located message, because the C99 backend has no runtime-failure channel. A `&Vec` receiver and an argument list other than two are refused at compile time. See 8.8.3.
- **10.133** `Vec::insert(i, x)`, `Vec::remove(i)` and `Vec::reverse()` are statements in the C99 backend, lowered to per-element helpers. `insert` grows the buffer by the `push` rule and shifts the tail with `memmove`; an index past `len` aborts. `remove` returns the element and shifts the tail down; an index at or past `len` aborts. `reverse` walks the ends inward and exchanges slots. A shared `&Vec` receiver is refused for all three, and `insert`/`remove` on `Vec<String>` move element pointers without copying the strings. `len()` after the Python backend's `insert`/`remove` still trips its boundary check, so those shapes are compared against the C99 result alone.
- **10.134** `Vec::sort()` is a statement in the C99 backend and lowers to a pointer-only insertion sort over the buffer: element magnitude compares with `>` for numeric elements and with `strcmp` for `String`, so the ordering matches the Python backend for scalars and sits outside its boundary check for strings. Duplicates keep their relative order, the helper is O(n^2) and documented as such, an argument list is refused, and a shared `&Vec` receiver is refused.
- **10.135** `Result::ok()` and `Result::err()` are available in the C99 backend on a named receiver and return the payload as `Option`: `ok` yields `Some` when the tag is the success variant, `err` when it is the error variant, and the other side yields `None`. The helper is named `_as_ok`/`_as_err` because the plain names are already the tag constants, and both sides are registered as `Option` instances of their payload type. `Option::take()` empties the slot, writes the `none` tag, and returns the old value; it is refused on a borrowed `Option` and on a receiver that is not a plain name.
- **10.136** A `String` value in the C99 backend answers three borrowed predicates: `starts_with(p)` compares `strlen(p)` bytes with `strncmp`, `ends_with(p)` compares the tail only when `strlen(p) <= strlen(s)`, and `contains(p)` tests `strstr`. Each returns the backend's `bool` (`int`) and none of them allocates or copies, so a `String` receiver may be a parameter, a local or a literal. Empty arguments follow the `strncmp`/`strcmp`/`strstr` result, which matches the Python backend for `starts_with` and `contains`; `ends_with()` is true in both.
- **10.137** `Vec::rotate_left(n)` and `Vec::rotate_right(n)` are statements in the C99 backend. `rotate_left` copies the first `n` slots into a temporary buffer, shifts the remainder down, and writes the buffer at the end; `rotate_right(n)` is `rotate_left(len - n)`. Both abort when `n` is negative or greater than `len`, no-op when `n` is `0` or `len`, work per element instantiation so a `Vec<String>` moves pointers, and refuse a shared `&Vec`. The temporary buffer is freed in the same helper, so the call leaves no allocation behind.
- **10.138** In the Python backend a trait item with a body is a default method: the body is recorded during the pre-scan and re-bound to every `impl Trait for T` that does not define the same name, so `impl Greet for P { fn hi(&self) -> i64 { self.v } }` answers `p.twice()`. An impl body overrides the default; defaults are per impl target, not shared state. A trait item without a body stays abstract: the impl receives a stub that raises `NotImplementedError` at the call, preserving the missing-override diagnostic instead of turning it into an `AttributeError` on the struct. The C99 backend has no trait lowering, so this contract is Python-only; the native backend inherits Rust's own rules.
- **10.139** In the Python backend `Box<dyn T>` is a runtime trait object: `Box::new(v)` behind a `Box<dyn T>` annotation lowers to `_dyn(v, T)`, which records the concrete class, builds a method table from the names `T` declares (including default methods and abstract stubs), and dispatches every later call through that table. The box is created at three sites: a `let` binding annotated `Box<dyn T>`, a `return` whose function result is `Box<dyn T>`, and an argument passed to a direct call whose parameter is `Box<dyn T>`. An annotation of `Box<dyn T>` erases to `object`, so a dyn value may cross a parameter boundary and be called without a compile-time impl list; two impls of one trait stay distinguishable at run time. A missing impl fails with `NotImplementedError("<Trait>::<method> is not implemented")` naming the trait item, not a bare `AttributeError`. Outside a dyn annotation `Box::new(v)` is the value itself, since a box is a pointer in this model, and `Box::new` with any argument count but one is a translation error. The C99 backend has no trait lowering and already rejects any `trait` item by name, so no dyn path exists there; the native backend keeps Rust's own `Box<dyn Trait>` semantics and is not covered by this clause. See 10.138.
- **10.140** On the Python backend an `[T; N]` annotation is accepted and lowers to a list of `T`; the length stays in the annotation and is not enforced at run time, because a mismatch is caught by indexing/`_at` rather than by the type. The declared element type is what the move checker renders, so `[i64; 3]`, `[String; 2]`, `[T; N]` as a struct field and the `[value; count]` initialiser all behave like a fixed-length list. The check that used to crash here (`TypeArray.elem`) is replaced by the node's real `inner`/`size` fields, and the array's length is printed in the rendered type. An element read follows the ordinary `Copy` rule of 8.16: a copyable element is a read, a non-`Copy` element is a move. The C99 backend rejects `TypeArray`, `TypeTuple` and `TypeAlias` by name (`C99UnsupportedError`), so none of 10.140-10.141 lower there; the native backend keeps Rust's own array and tuple semantics.
- **10.141** On the Python backend a tuple field `.0`/`.1` is a `Field` node whose name is decimal digits and lowers to a subscript; nested access such as `pair.0.1` is split back into two fields because the lexer sees it as one float token. A tuple declared `mut` is lowered to a list, so `p.0 = x` writes the slot instead of failing on an immutable tuple; an immutable tuple keeps tuple identity. A `type Pair<T> = (T, T)` alias substitutes its parameters at every use site before the annotation is lowered, recursively through `TypeRef`, `TypeSlice`, `TypeArray`, `TypeTuple` and `TypeFn`, so `Pair<i64>` becomes `(i64, i64)` and `Quad<T> = (Pair<T>, Pair<T>)` resolves two levels. Substitution is type-directed only for the alias body: it does not re-check that the initialiser's element types match, which stays the ordinary boundary check's job.
- **10.142** On the Python backend a trait object can be stored in a `Vec` element and in a struct field: `Vec<Box<dyn T>>` wraps each `Box::new(x)` of a `vec![...]` initialiser, `push` on a binding or borrowed parameter of that type wraps its argument, and a struct field typed `Box<dyn T>` wraps the value in the struct initialiser. The binding table is recorded per function from the `let` annotation and the parameter list, so a `&mut Vec<Box<dyn T>>` parameter keeps its element trait. Iteration yields the boxed value, so `for b in &v { b.area() }` dispatches through the table. A `Vec<Box<dyn T>>` value is still a list of boxes at run time; indexing, `len()` on a shared receiver and the boundary rules of 10.139 apply unchanged. Element assignment `v[0] = Box::new(..)` on a named `Vec<Box<dyn T>>` binding wraps the value, so a written slot is the same kind of object as a read one; a `Box<dyn T>` enum payload is not wrapped and is not claimed by this clause.
- **10.143** On the Python backend every site that knows a declared type erases through one function, `_lower_to_type(node, expected)`: a `let` annotation, a `return` against the function result type, a direct call argument against the parameter type, a struct-literal field against the field type, an enum variant payload against the variant field type, an indexed assignment against the container's element type, and `push` against the same. A `Box<dyn T>` expected type wraps `Box::new(x)` into `_dyn(x, T)`; a `Vec<Box<dyn T>>` expected type wraps each element of a `vec![...]` or `[x; n]` initialiser. Sites that have no declared type (a bare expression, a method receiver) do not erase, so the rule is "declared type in, table out", not "guess from the value". This replaces the six separate call sites 10.139-10.142 introduced; the observable behaviour of those clauses is unchanged, and a new storing site is added by calling this one function rather than by editing a translator branch.
- **10.144** On the Python backend a trait object also survives three positions that are not a plain binding: an enum variant payload typed `Box<ins>dyn</ins> T` is boxed at construction, so `Held::Item(Box::new(x))` stores a table and a missing impl names the trait item; `boxed.downcast::<T>()` returns `Option<T>`, yielding `Some` with the concrete value when the runtime class matches and `None` otherwise, and raising `TypeError` when the receiver is not a trait object, because a silent `None` would hide the mistake; a `&mut self` trait method called through the table mutates the underlying object, since the table entry receives the boxed instance itself, so `b.bump(); b.get()` observes the increment. What is still outside: assigning a whole new value through `*b`, downcasting from a `&dyn` borrow, and erasing a value whose type is only known at a call site inside a closure body.- **10.87** `polyglot diff --animate --out FILE` MUST write one self-contained HTML page (no network assets) that marks changed, added and removed declarations and steps through the changed ones one at a time. It MUST NOT claim to re-layout the tree or to show the new behaviour; the footer MUST say what is and is not compared. See 10.77.
- **10.145** On the C99 backend `Box<dyn Trait>` lowers to a pair of `void *self` and a pointer to a generated vtable, and a trait impl lowers to ordinary receiver-first functions plus one vtable entry per method derived from the same `FnDecl`, so `b.area()` and the direct call cannot disagree. `let b: Box<dyn Trait> = Box::new(S { .. })` mallocs a copy of the struct, and the binding is released at scope exit by the same drop registry as every other owning local. The slice is explicit: `&self` receivers, no method parameters, scalar results, and structs without owning fields; a `&mut self` method, a missing impl method (reported by name), a trait method with parameters, or a dyn type no struct implements is refused rather than guessed.
- **10.146** A slice pattern that is not the whole pattern MUST be lowered through one seam on the native backend: a `Vec` reached through a struct field is matched at `field.as_slice()`, an enum payload at `payload.as_slice()` inside a nested match, and a `Vec<Vec<i64>>` through a `Vec<&[i64]>` view built with one `map`/`collect` step. The seam requires exactly one slice-pattern carrier plus a wildcard fallback, no guard, one nesting level, and a place expression as the struct scrutinee; any wider shape is refused with `E007` naming the pattern, because a nested match cannot fall back to an outer arm. The carrier may be a struct field, a single-field payload, one argument of a multi-field payload, or a slice nested inside a top-level slice pattern; a rest segment anywhere in the pattern is part of the same length-and-tail test and does not change the seam.
- **10.290** The C99 backend accepts `Vec<i64>`, `Option<i64>`, `Option<usize>`, `Result<i64, i64>`, `Result<i64, String>` and `#[repr(C)]` structs with scalar fields in a function signature so `polyglot export --backends c99` can carry those shapes. The C ABI uses one public struct per shape: `poly_vec_i64` (`data`, `len`, `cap`), `poly_option_i64`, `poly_option_usize`, `poly_result_i64_i64`, `poly_result_i64_string` and a named `typedef struct` mirroring each `#[repr(C)]` struct. The exporter writes the public typedef in the header and converts field-by-field to the lane's internal `pg_*` type at the wrapper, so the two translation units never share a struct tag by accident. A `Vec` parameter is borrowed (10.118), a returned `Vec` transfers ownership, `Option`/`Result` payloads are copied by value, and a struct crosses by value. `Option`/`Result` with a wider payload, and a struct with a `String`, `Vec`, enum or nested struct field, remain refused by name. `for x in v` over a by-value `Vec<i64>` lowers to an index loop over `data[0..len]`, so the same source works on both lanes. See 10.117, 10.118 and 10.128.
- **10.291** `polyglot build FILE --all` MUST write the exporter's Python, C99 and Zig artifacts in one command, using the same `export_file` path as `polyglot export` and the same `<stem>.py`, `<stem>.c`, `<stem>.h`, `<stem>.zig` names. `--out-dir` selects the destination; without it the artifacts sit beside the source. A backend that refuses its shape is reported on stderr and MUST make the command exit 1, while a source-level error exits 2 before any artifact is written. See 10.290 and 10.128.
- **10.292** A `let` binding without an initializer MUST be checked for definite assignment. The pass is path-sensitive at statement granularity: an `if` without an `else`, a loop that may run zero times, and a branch that does not diverge leave the binding uninitialized after the join, while an `if`/`else` whose branches both assign, an assignment before the read, or a diverging branch does not. Reading such a binding on a path that may not have assigned it MUST raise `E019` (`UninitializedReadError`) with the binding name and read position. It tracks direct name bindings (including tuple and struct patterns and function parameters), method bodies in `impl` blocks, and stops at constructs it cannot model instead of inventing an error. See 3.1 and 10.46.
- **10.293** The C99 export lane MUST carry every scalar width `i8`–`i64`, `u8`–`u64`, `isize`, `usize`, `f32`, `f64` and `bool`, mapping each to the matching `<stdint.h>`/`<stddef.h>`/`<stdbool.h>` type. Integer literals MUST carry the suffix that keeps the declared width, so narrow arithmetic wraps at that width instead of widening through `int`. `panic("message")` in an exported function MUST lower to a message on `stderr` and `abort()`, and MUST NOT unwind into the foreign caller. `match` arms MUST accept or-patterns, guards and identifier binding patterns over scalar scrutinees; a shape the lane cannot mirror is still refused by name rather than guessed. See 10.128 and 10.290.
- **10.295** A scalar borrow crosses a call as a pointer, not as a copy. On
  python an address-taken scalar local is a `_MutCell` and the callee reads and
  writes it through `get`/`set`; a reference parameter is that cell, so
  `*r = *r + 1` updates the caller's binding and a second call sees the first
  write. On c99 `&T`/`&mut T` over a scalar is `const T *`/`T *`, a reference
  parameter is dereferenced on read and on assignment, and a call argument is
  the address of the caller's slot. The c99 bus also lowers a struct pattern
  recursively: each field pattern tests `scrut.field`, a nested struct pattern
  recurses into that field, `PatBinding` tests its inner pattern and binds the
  whole field, and an or-pattern without bindings joins the alternatives. A
  `PatStruct` field whose name is not declared is refused by name. `std::cmp::max`
  and `std::cmp::min` lower as `((a) > (b) ? (a) : (b))` and the min mirror.
  See 8.23.39 and 10.294.
- **10.294** Tier 2 language basics are shared across the lanes that claim them. Two `&mut` borrows of distinct fields or indices of one place are disjoint and MUST be accepted; a borrow of the whole place still conflicts with either. The Python lane carries a real mutable reference for a field or index place (`_MutRef`), so `*r = v` writes the place rather than a copy; `*x` where `x` is a scalar, or a guard the lane did not bind, remains `E003`/a translation error. Labelled `break`/`continue` MUST reach the named loop on python and native, and c99 lowers them to generated `goto` labels with the scope-exit drops for the abandoned blocks. A user `IntoIterator` MUST drive `for` on python (through `__iter__`) and native (through one `.into_iter()` call). `#[repr(C)]` on a unit enum MUST emit on Rust and cross a c99 function boundary as its integer representation; a payload `#[repr(C)]` enum is refused by c99. `pub use` MUST re-export one name, `self::`/`super::` MUST resolve in the flattened module tree, and a facade module MUST pull its own dependency even when the root imports only the facade. A fixed array of scalars MUST lower in c99 as `base name[N]` for a local literal, a parameter and index assignment; an array return or struct field is still refused. A `static`/`static mut` MUST be mutable storage on python, native and c99, with native using a `Mutex<T>` and c99 a file-scope `static`. See 8.23.35, 10.278 and 10.140.
- **10.296** The language server MUST advertise `colorProvider` and answer `textDocument/documentColor` for the standard library constructor calls `Color::hex(0xRRGGBB)`, `Color::rgb(r, g, b)` and `Color::rgba(r, g, b, a)`. Only integer literal arguments are read; a computed channel is skipped rather than guessed. Each result MUST carry the range of the whole call and channels scaled from `0..255` to `0..1`; `rgba` scales its alpha, while `hex` and `rgb` report opaque alpha. The language itself has no colour literal, so this provider reports these calls and claims no new token type. See 9.22 and 10.40.
- **10.88** `polyglot explain --wiki --out FILE` MUST build a static HTML page from the explain metadata with one anchored section per code, and MUST HTML-escape every field. The page is generated from the same table `explain` prints, so a new code appears without a second edit. See 10.84.
- **10.89** `polyglot fix --cross-backend` MUST run the file on the Python backend and then attempt the native backend. When Python accepts and native rejects, it MUST print the native code and exactly one suggested next move drawn from an explicit table; when both accept it MUST say there is no difference; a missing toolchain MUST exit 2 as unavailable and MUST NOT be reported as a rejection. Advice that has not been verified against the native translator MUST NOT be added to the table. See 10.79.
- **10.90** The language server's completion MUST append type-aware snippets after the symbol list: `<receiver>push` on a `Vec<T>` receiver MUST offer `<receiver>.push($1)` as a snippet, and `<receiver>len` MUST offer `<receiver>.len()`. The receiver table MUST be built from typed `let` bindings and `vec![...]` initialisers in the parsed document only; a receiver whose type is not visible MUST get no snippet, because guessing would produce an edit the checker rejects. See 10.80.
- **10.91** `polyglot test --stub` MUST emit one `#[test]` per modelled signature, skip `main`, existing `#[test]` functions and generic functions, and MUST choose a body that has the declared return type (`0`, `false`, `0.0`, `""`, or empty for unit). A signature whose return type has no literal stub MUST be listed as skipped rather than given a wrong body. `--out FILE` writes the stubs. See 10.78.
- **10.92** `polyglot graph <file>` MUST extract calls between declarations and MUST report repeated calls as one edge with a count. `--out FILE` MUST write a dependency-free SVG with one box per declaration and one line per edge; layout MUST place functions by distance from a root and MUST terminate on a cycle. Calls to names that are not declared MUST be listed as external rather than drawn as nodes. See 10.91.
- **10.93** `polyglot why --file PATH` MUST report, for every typed binding, the declared type, the reconstructed expression type and the rule that produced it, and MUST state that the walk is reconstructed because the checker records no unification steps. A literal that adapts to the annotation MUST be marked as adapting, not as a conflict. The positional `why <file>` diagnostic mode MUST keep its behaviour. See 10.84.
- **10.94** Change plans MUST hash the normalised shape of every function, MUST report the changed functions and MUST expand the set through callers transitively. The language server MUST NOT re-publish diagnostics for a document whose function hashes are unchanged. The plan MUST describe itself as advisory: checking still runs over the whole program, because the checker has no per-function entry point. See 10.23.
- **10.289** `polyglot why CODE` (a positional argument that matches `E<three digits>` and names no existing file) MUST print the same fix-oriented explanation as `polyglot explain CODE` and exit 0. A positional path still takes the diagnostic mode of 10.74, and `--file` still takes the inference walk of 10.93. The two forms MUST be distinguishable without guessing: a code is tried only when the argument does not exist as a file.
- **10.95** `polyglot lint --cross-file ROOT` MUST decide "uncalled" from the union of calls over every `.poly` file under the root, MUST still report unused bindings and inline hints per file, MUST print `path:line:col`, and MUST list a file that does not parse as skipped instead of aborting the scan. See 10.81.
- **10.96** `polyglot refactor <file>` MUST be read-only and MUST suggest (a) a `for` rewrite for a `while i < …` whose body increments `i` once at the end and indexes with `i`, and (b) an extract-function candidate for two identical statement sequences of at least two statements in one block. It MUST say that nothing was rewritten, because extraction requires free-variable analysis and a scope-aware splice. See 10.92.
- **10.97** `polyglot game [--level N]` MUST be a plain-text terminal level with no window and no new dependency. A level MUST show the failing source, two candidate edits, and MUST verify the chosen edit with the same `check` path the compiler uses; the output MUST state whether the compiler agrees. `--list` MUST work without a terminal. See 10.40.
- **10.98** `polyglot parity --report --out FILE` MUST write the same comparison the text mode prints as a standalone HTML page, MUST escape every captured field, and MUST distinguish "agree", "differs" and "unavailable" rather than reporting an unavailable backend as a failure. See 10.79.
- **10.147** In the Zig backend a closure that reads a binding from the enclosing function is refused with `E008` instead of lowered. Zig has no closure type: a lifted function cannot see the enclosing frame, and copying the value into a struct would require an allocation the backend does not model, so the only honest options are to refuse by name or to compile a program with different semantics. A capture-free closure is lowered (8.12.29). The Python and native backends do lower capturing closures.
- **10.148** In the Zig backend a `Box<dyn Trait>` is not dropped at scope exit: the box owns an allocation made through the module allocator, and the backend does not track owning trait objects in its scope-exit cleanup. A long-running loop that boxes per iteration therefore grows until the process ends. The Python, native and C99 backends drop boxed values (C99 through the scope-exit drop registry, SPEC 10.145).
- **10.149** In the Zig backend a `Vec<T>` binding is released only when a pessimistic escape scan proves the buffer stays in the function. A vector returned, pushed into another vector, stored in a struct or passed by value is treated as moved and is not released, so the receiver owns it. A vector that escapes through a path the scan does not model (for example through a `Vec` element read back and re-pushed) is not double-freed, but may be leaked. The Python and native backends reclaim every vector deterministically.
- **10.150** In the Zig backend a slice-pattern `match` over a `Vec<T>` lowers to an if-chain of element counts, so arms are tested in source order and a later arm with an equal count is unreachable rather than reported. An arm that binds more elements than the pattern states, and a rest pattern that tries to bind a suffix, are not represented: the rest is only a length test.
- **10.151** The language server's completion MUST expand a path that names an enum declared in the open document into that enum's variants, as `EnumMember` items whose detail is the qualified form (`Color::Rgb(i32, i32, i32)` for a payload variant). The partial segment after `::` filters the list, and an empty segment lists every variant. A path that does not name a declared enum MUST produce no variant items, because a guessed name is an edit the parser rejects. See 10.90.
- **10.152** The language server MUST answer `textDocument/signatureHelp` for a call whose callee is a free function or an `impl` associated function in the open document, with one signature carrying the rendered parameter list, the result type when declared, and the zero-based index of the argument under the cursor, clamped to the last parameter. A method call is resolved by name across every `impl` in the document rather than by receiver type, because the server has no type checker; an ambiguous name lists every declaration that shares it, and no call at the cursor MUST answer `null`. See 10.150 and 10.90.
- **10.153** The language server MUST answer `textDocument/inlayHint` with a `: Type` hint after every `let` binding that has no annotation and whose initialiser `api/inference.py` reconstructs, using that module's narrow rule set; the hint carries the rule steps as its tooltip. A binding whose type the walk reports as not reconstructed MUST get no hint, and an annotated binding MUST get none either, because the annotation is already visible. See 10.150 and 10.89.
- **10.154** `mod foo;` MUST load `foo.poly` or `foo/index.poly` relative to the declaring file and give the loaded items the module name `foo`, whether or not the file is called `index.poly`, so `foo::helper()` resolves exactly as it does for an inline `mod foo { .. }`. A missing target MUST raise the include-not-found error with the declaring file as the reported location. An inline module keeps its own items and is not reloaded from disk.
- **10.155** `use module::name;` MUST bind the leaf name and `use module::name as alias;` MUST bind the alias, in the module that declares the `use`, to the same mangled symbol a qualified `module::name` call resolves to. A target that is not exported from its module MUST stay unbound rather than be imported privately, and a local binding of the same name MUST keep precedence. The binding covers calls, type names and struct literals.
- **10.156** The language server MUST answer `textDocument/documentHighlight` with every `IDENT` token whose text equals the identifier under the cursor, as `Text` highlights; a position that is not on an identifier MUST answer an empty list. `textDocument/selectionRange` MUST answer one chain per requested position: the word, then the whole line, then the whole document, so a client that shrinks repeatedly always terminates. See 10.151.
- **10.157** The language server MUST answer `workspace/symbol` from the open buffers only, filtering case-insensitively by name and reporting `SymbolKind` values (Struct 23, Enum 10); an unopened file is not indexed and the result is capped at 200 entries. `textDocument/prepareCallHierarchy` MUST answer for a declared function, and the incoming/outgoing requests MUST list callers and callees with the call-site range, resolving method calls by name. `prepareTypeHierarchy` MUST answer for a struct or enum, `supertypes` MUST list the traits that type implements, and `subtypes` MUST list the types that implement the queried trait. See 10.152.
- **10.158** `polyglot explain --example CODE` MUST print the recorded wrong and fixed snippets and a note saying which kind of recipe the code is: a multi-file code names its files, a command-line code says it is not a program, and a single-file code says the snippet is a fragment rather than a whole program. A missing code MUST exit 2 and an unknown one MUST exit 1.
- **10.159** `polyglot test --coverage` MUST run every `#[test]` function and report function coverage: how many declared functions ran, which ran, and which did not. The unit MUST be the function, because the generated Python lines are not mapped back to source; a file with no `#[test]` function MUST exit 2 and MUST say that nothing was measured rather than report 0/0.
- **10.160** `polyglot repl --load FILE` MUST compile the file into the session namespace before reading input, defining its functions and types without running its `main`; the flag MAY be repeated. A load failure MUST print the error and exit 2 before any input line runs.
- **10.161** A trait MAY declare associated types (`type Item;`, optionally with a default) and name them in signatures as `Self::Item`. Parsing MUST keep the name, and the trait layer MUST report `E006` when an `impl` omits an associated type the trait declares. The type is not substituted into monomorphisation: `Self::Item` is accepted and checked by name, not resolved to the impl's concrete type.
- **10.162** `textDocument/publishDiagnostics` MUST also carry `polyglot lint`'s dead bindings, as severity 4 with tag `Unnecessary` (1) and code `lint/dead-code`. The `Deprecated` tag (2) is not emitted because the language has no `#[deprecated]` attribute for it to mark.
- **10.163** `textDocument/onTypeFormatting` MUST be advertised with `}` as its first trigger and a newline as the further trigger, and MUST return edits for the current line only.
- **10.164** `textDocument/rangeFormatting` MUST reformat only the requested lines. The formatter MUST change whitespace only — four spaces per open brace, no trailing whitespace — because rewriting content the parser cannot round-trip would be a silent edit; braces inside strings, character literals and comments MUST NOT affect the depth.
- **10.165** A trait MAY declare `async fn` signatures and an `impl` MAY supply `async fn` bodies. The parser MUST accept both and MUST mark the method `is_async`. This is a syntax and check-level guarantee only: `await` points are still executed inline, because there is no scheduler to suspend on.
- **10.166** `textDocument/prepareRename` MUST return the range of the whole identifier under the cursor and its text as the placeholder, or `null` outside an identifier.
- **10.167** `textDocument/linkedEditingRange` MUST return every occurrence of the identifier in the document plus a word pattern, so a client can rename them together.
- **10.168** `textDocument/moniker` MUST return one document-local moniker (`scheme: "polyglot"`, `unique: "document"`, `kind: "local"`) for the symbol under the cursor. It is not a cross-project identifier: the server has no workspace index.
- **10.169** `workspace/didChangeWatchedFiles` MUST re-publish diagnostics for every open document rather than crash or ignore the notification. Closed files are not re-read, because the server only holds the text the client sent.
- **10.170** The semantic-token legend MUST classify arithmetic, comparison, logical, assignment and borrow operators as `operator`, so a client can colour them without re-lexing.
- **10.171** Matching a reference against a non-reference pattern MUST work without an explicit dereference: `match o` where `o: &Option<i64>` binds `x` from `Some(x)`. The deref is implicit and MUST NOT change what the arm body sees.
- **10.172** `polyglot profile --hotspots` MUST print only the program's own functions, ordered by self time, and MUST say that the runtime helpers were omitted; `--limit` still bounds the row count.
- **10.173** `polyglot docs --generate PATH --json` MUST print the collected declarations as a JSON array with `kind`, `name`, `signature`, `line`, `documented` and `doc`.
- **10.174** `polyglot docs --generate PATH --coverage` MUST print the count of declarations that carry a `///` block, as `doc coverage: N/M declarations documented`.
- **10.175** `polyglot docs --generate PATH --index` MUST print one line per documented declaration in source order, with kind, name, line and the first doc line.
- **10.176** `polyglot docs --generate PATH --search TERM` MUST match doc text case-insensitively and MUST exit 1 when nothing matches.
- **10.177** `polyglot docs --generate PATH --test` MUST run each ` ```polyglot ` block in a `///` block on the Python backend, name the line of any failure, and exit 1 if any example fails.
- **10.178** A `const` declaration whose initialiser is a simple expression of literals and earlier constants MUST evaluate to its value — `const BASE: i64 = 2 + 3;` then `BASE * 2` yields 10. Evaluation happens in the translator, not in an earlier constant-folding pass.
- **10.179** `polyglot run --benchmark --rounds N` MUST run `main()` N times on the selected backend, print min, median and max wall-clock time, and state that the numbers are host timings on one backend, not a cross-backend comparison. A file without `main()` MUST exit 1 and name the missing entry point; the flag MUST NOT be claimed to measure compile time.
- **10.180** `polyglot run --coverage` MUST run `main()` once and report function coverage as "N/M after one run of main()", naming the functions that ran and the ones that did not. The unit is the function and the output MUST say so; this is the same measurement as 10.159 with an entry point instead of `#[test]` functions, and it MUST NOT be reported as line coverage.
- **10.181** `polyglot check --fix` MUST apply the first safe edit `polyglot fix` would apply, then re-run the check; a clean file MUST print "nothing to fix" and exit 0, an error with no safe edit MUST exit 1 with the diagnostic, and a fix that leaves the file failing MUST be reported as still failing rather than as success.
- **10.182** `polyglot new --minimal` MUST write only `main.poly` and omit the README, leaving the project runnable with `polyglot run main.poly`. The default project keeps the README, so the flag is a subtraction, not a different layout.
- **10.183** The language server MUST answer `textDocument/formatting` with the whole-document edits of the same whitespace formatter `textDocument/rangeFormatting` uses: indentation normalised to four spaces per open brace, trailing whitespace removed, nothing else rewritten. Already-formatted text MUST produce no non-empty edit, and a brace inside a string or comment MUST NOT change the depth.
- **10.184** `textDocument/rename` MUST return a `WorkspaceEdit` that rewrites the declaration and every identifier token spelled the same, found by the lexer so that a name in a comment or string is not an occurrence. A `newName` that is not an identifier MUST answer `null` rather than an edit the parser would reject; the rename is document-local by name and MUST NOT claim cross-file scope. `prepareRename` keeps its 10.168 behaviour and the capability advertises the prepare provider.
- **10.185** `textDocument/foldingRange` MUST additionally fold a run of consecutive `import`, `use` and `mod` lines as a range of kind `imports`, and MUST NOT fold a single such line, because a one-line fold hides nothing.
- **10.186** Function attributes MUST round-trip into the Rust backend as written for `#[inline(always)]`, `#[cold]`, `#[track_caller]`, `#[must_use]` (Result-returning functions) and `#[allow(...)]`; `#[allow]` with no argument list is dropped because it grants nothing. Other backends ignore these attributes, which is a platform-defined exemption: they describe a Rust code generator hint, not program semantics. The whitespace formatter MUST NOT confirm an edit it cannot express (10.184).
- **10.187** `check --json` MUST print exactly one JSON object on stdout: `{"ok": true, "file": ...}` for a clean file and `{"ok": false, "diagnostics": [...]}` otherwise, using the same diagnostic payload `--error-format json` emits. `check --quiet` MUST print only the first line of the rendered error, dropping help and notes, and MUST keep the exit code. `check --watch` MUST re-run the check whenever the file's mtime or size changes, MUST keep watching after a failing check, and MUST exit 2 when the file does not exist.
- **10.188** `explain --json` MUST emit one object with `code`, `lang`, `title`, `meaning`, `wrong`, `fixed`, `tip` and `partial` (true when the explanation is a translation), and MUST list codes as `{"codes": [...]}` when no code is given. `rename --dry-run` MUST be the same flag as `rename --check` and write nothing.
- **10.189** User-written `impl From<T>`, `Clone`, `PartialEq` and `Hash` MUST run on the Python and Zig backends. On Zig a `&self` receiver MUST be typed `*const T` so an immutable binding can call it, `P::from(x)` MUST resolve to the `P_from` free function the impl emits, and `==`/`!=` on a user type MUST call its `eq` when one is defined, on either operand's type.
- **10.190** `parity --json` MUST print one object with `ok`, `comparable`, the two outcome objects (`exit_status`, `stdout`, `error_code`, `unavailable`) and `mismatches`, and MUST keep the exit codes of the text mode: 0 agree, 1 mismatch, 2 not comparable.
- **10.191** `graph --format` MUST accept `text` (default), `dot`, `json` and `svg`. `dot` MUST be Graphviz source with one node per declaration, dashed boxes for external callees and an edge label only when a call site is repeated; `json` MUST carry `nodes`, `external`, `calls` and `edges`; `svg` MUST keep writing to `--out`.
- **10.192** `polyglot fmt <files...>` MUST rewrite each file with `format_lines` under the default four-space unit and MUST write nothing when the file is already formatted. `--check` MUST report each file that would change and exit 1 without writing. `--config` MUST read `{"indent": N}` with N in 1..8 as the unit and exit 2 for any other payload; an unreadable file MUST exit 2. Formatting a file that is not valid source is allowed because the rules are whitespace-only, and `textDocument/formatting` MUST share them.
- **10.193** `debug --watch` MUST re-run the debugger whenever the file's mtime or size changes, MUST keep using `--commands` (stdin is consumed once and cannot be replayed), and MUST exit 2 when the file does not exist.
- **10.194** `repl --history [FILE]` MUST append every non-blank submitted line to FILE (default `.polyglot_history`) before it is compiled, MUST flush per line so an interrupted session keeps its tail, and MUST disable recording with a printed error if the file becomes unwritable rather than ending the session.
- **10.195** `new --template` MUST accept `hello`, `counter`, `math` and `starter`. Each non-`starter` template MUST write a `main.poly` that runs to the documented result without any literal brace placeholder in its output, and an unknown template MUST be refused with exit 2. The default stays `hello`; `--minimal` still removes the README.
- **10.196** The bound checker MUST satisfy `Clone`, `Copy`, `Debug`, `Display`, `PartialEq`, `Eq`, `Hash`, `Default`, `Send` and `Sync` for the scalar types listed in `compiler/types/traits.py`, and MUST treat `Vec`, `Option`, `Result` and `Box` as satisfying the container traits **without** checking the element type — a documented over-approximation, not an elementwise proof. `Ord`, `PartialOrd`, `FromStr` and user-defined `Display`/`Debug` are **not** in the builtin table: user-written impls of them type-check but are not lowered into runtime dispatch on Zig (SPEC 10.189 covers the four traits that are). `docs --test/--coverage/--json/--search/--index --generate` are one command and MUST stay one command.
- **10.197** An `impl Default for T` with a `default() -> T` associated function MUST make `T::default()` run on the Python and Zig backends, and the Zig lowering MUST discard every parameter it does not read rather than rename it, so an impl body that ignores `self` compiles. `Send`/`Sync` MUST be satisfied for the primitive table only; a user type MUST need an impl. `Drop`/`Deref` and a derived `Copy` are NOT lowered: `Drop` has no deterministic scope-exit insertion outside C99, and `Deref` has no dereference operator on user types.
- **10.198** `bench --json` MUST print one object `{"rounds": N, "samples": [{"name": ..., "median_ms": ...}]}` for the four stages the text report names, MUST keep `--rounds` as the only repetition control, and MUST NOT add a warmup or comparison mode (10.63).
- **10.199** Attribute argument text MUST survive parsing unchanged enough to re-emit: a parenthesised list MUST keep string literals quoted (so `#[deprecated(note = "…")]` does not become bare words), and the keyed form `#[name = "…"]` MUST be parsed with the `=` token and re-emitted with the same `=` rather than as a call. `#[deprecated]`, `#[doc(hidden)]`, `#[doc(alias=…)]`, `#[allow(...)]` and `#[must_use]` (with or without a message) MUST be emitted on the Rust backend by the attribute loop in 10.186/10.197; other backends ignore them.
- **10.200** Builtin expression macros MUST be folded before code generation, per file: `stringify!(...)` becomes a string literal of the argument tokens, `concat!(...)` of literal strings/numbers becomes one literal, `line!()`/`column!()` become integer literals of the call site, `file!()` the compiling file's path, `env!("K")` the build environment value (an unset variable is an error), `option_env!("K")` an `Option<String>`, `include_str!("p")` the contents of `p` resolved against the file that contains the call, and `compile_error!("m")` aborts the build with `m`. Because the result is an ordinary literal, all backends see the same node; parity is unaffected. `include_bytes!` and `cfg!` remain unimplemented (byte-string and configuration-set representations do not exist).
- **10.201** `test --coverage` MUST offer the same function-coverage numbers as JSON (`--json`: file, mode, unit, covered, total, percent, called, never, tests) and as a standalone HTML page (`--html`, written to `--out`), in addition to the text view. `test --generate --fail-fast` MUST stop the generated run after the first failing case; the report then describes only the cases that ran, so the header counts stay truthful.
- **10.202** Configuration predicates MUST be explicit: `--cfg KEY=VALUE` (repeatable, accepted anywhere in argv) is the only source, a key that was not configured is false, and `#[cfg(...)]` on an item drops that item when false while `cfg!(...)` folds to a boolean literal. `not(...)`, `all(...)` and `any(...)` compose. There is no manifest or feature resolver, so a build's items are determined by the invocation alone.
- **10.203** A trailing `where` clause on functions, structs and impl blocks MUST be parsed and folded into the same generic bound list the checker reads (`where T: A + B`). There is no separate enforcement path: a `where` clause and an inline `<T: A + B>` are the same bound list, so the two spellings cannot diverge. Lifetimes inside `where` remain skipped, as they are in the angle-bracket list.
- **10.204** The language server MUST run over stdio by default and, with `--port N`, over a single loopback TCP connection on 127.0.0.1 (port 0 selects a free port and the chosen port is reported on stderr, never stdout). `--log FILE` MUST append one line per received request or emitted notification to FILE. The protocol surface is the same in both transports.

- **10.297** `yield` is a real keyword on the python lane: `compiler/core/lexer.py`
  maps it to `YIELD`, `compiler/core/ast_nodes.py` holds one `Yield` node with an
  optional value, and `parse_prefix` accepts it in both statement and expression
  position. `backends/python/translator.py` lowers the node to a Python
  `ast.Yield`, so a function whose body contains one becomes a Python generator
  automatically; the caller writes `for value in numbers()` and never writes a
  state machine or calls `next()`. `compiler/types/framework.py` scans a
  function body for `Yield` and reports `E003` unless the annotated return type
  is `Iterator<T>` or `Generator<T>` with at least one type argument; the check
  is shape-only and does not yet unify `T` with the yielded expression. The
  surface runs on all five lanes (10.300): Python uses native generators,
  native Rust a thread-backed carrier, C99 a stackful `ucontext`/fiber/pthread
  carrier, and Zig and WASM a suspended frame with a pc dispatch loop (Zig has
  no architecture-specific code left, so its generators build for any target
  Zig can emit). C99, Zig and native refuse tuple generator
  elements by name. Async generators remain outside this clause. See 8.23.40 and [docs/generators.md](docs/generators.md).

- **10.298** The inferrer already gave every unannotated `let` a fresh type
  variable and solved it from the initializer, and `_int_literal_type` already
  defaults a bare integer to `i64`; what was missing was the assignment place.
  `_walk_block` now infers an `Assign` target and value, then unifies them at the
  assignment node, and does the same for `CompoundAssign`; `let mut x; x = 42;`
  therefore binds `x` to `i64` at the first write. The expected/inferred
  argument order at the context check was reversed, so a `String` written into
  an `i64` binding printed `expected String, found i64`; it now prints
  `expected i64, found String`. `typecheck_assignment_diagnostics` keeps only
  diagnostics rooted at an assignment, and `polyglot check` prints the first as
  `E003` before the translator runs, so the old host `TypeError` no longer
  reaches the user. The whole-program diagnostics still carry known reference
  and trait-object false positives, which is why `check` uses the narrow view
  rather than every inference finding. See 8.23.41.

- **10.299** `TypeScheme` is a pair of quantified variable names and the type;
  `_generalize` resolves the type, removes the variables still free in the
  surrounding `env`, and stores the rest; `_instantiate` substitutes fresh
  variables at each `Ident` lookup. `_ExpressionInferrer` now infers a `Closure`
  as a `TypeFn` with fresh parameters, and `_infer_call` applies a `TypeFn` value
  to its arguments, which is what makes a generalized identity closure usable at
  two different types. The scheme environment is saved and restored per
  function. `let mut` and annotated bindings are deliberately not generalized,
  and only closure values are, so a mutable cell cannot change type through a
  polymorphic alias. See 8.23.42.
- **10.300** `compiler/ir/suspend.py` implements the frame plan required by
  8.23.43. `yield` is a first-class HIR node and a `yield` MIR instruction, not
  an opaque `op` placeholder. Liveness is instruction-precise: every suspend
  point records the values live immediately after it, walking backwards from
  the block's live-out set, so a temporary defined after the point is not
  spilled. The block liveness used here counts only upward-exposed uses, which
  keeps a loop-condition temporary defined before the branch out of the frame.
  The layout names `pc` as `u32`, fixes the four tags, emits one
  `PolyglotFrameLocals_<fn>` struct, and exposes `suspend_points`,
  `suspend_liveness`, `suspend_frame_layout` and `suspend_frame_plan`. This
  clause plans frames. Emission now sits on that plan: c99 runs a stackful
  `ucontext` coroutine, zig emits a suspended frame that a `pc` dispatch loop
  re-enters (no stack switching and no architecture-specific code), the python lane uses
  native generators, and wasm lowers each generator to a suspended frame with
  a pc dispatch loop, a step table and spilled locals, because the compute
  subset has no stack switching. `resume`/`send` are wired on all five lanes;
  `yield from` forwards a `send` into the delegated generator there too. See
  8.23.43, 10.297 and 10.301.
- **10.302** The shared front end lowers a list comprehension to the same
  `filter`/`map`/`flatten` Vec adapters a hand-written chain would use, and a
  dictionary comprehension to that chain plus `dict_from_pairs` from
  `std:collections`; no backend sees a new expression node. The native lane
  therefore inherits Rust iterator ownership, and the python lane evaluates the
  same chain over its list runtime. `dict_from_pairs<K, V>` relies on the
  monomorphizer's tuple and adapter inference rather than on an explicit
  turbofish at the call site. `std:path` and `std:time` are opt-in modules, not
  part of `std:prelude`: both are lexical/host-seam code limited to the python
  and native lanes, while c99 and wasm have no `__time_*` seam and refuse
  the calls with `E003`; Zig is outside the claimed subset and fails at build
  time without a language-level diagnostic. See 8.23.44, 7.2.

- **10.316** `{}` on a `bool` prints `true` or `false` in every lane. The c99 lane
  used `%d` for a bool, so `println!("{}", true)` printed `1` where the reference
  printed `true` — a divergence the deep fuzz mode found as `c99_mismatch`, not
  a design decision. The type is known at the print site, so the conversion is
  `%s` over `((value) ? "true" : "false")`; `{:?}` on a bool is the same text, and
  a bool inside a struct's `{:?}` was already spelled the same way. See 10.307,
  10.296.
- **10.315** `polyglot refactor --rename OLD=NEW --at LINE:COLUMN` renames exactly
  one binding, and only keeps the result if a second walk agrees. The edits are
  the declaration's name extent plus every `Ident` the walk gave that binding
  (`compiler/analysis/rename.py`), applied right to left so earlier offsets stay
  valid; comments and string contents are unreachable because an edit is never a
  text search. After splicing, the new text is parsed and walked again and its
  binding signature — `(name, kind, use count)` for every binding — must equal
  the old signature with exactly one name replaced, or nothing is written. Four
  refusals are stated rather than worked around: an `item` (its `Path` uses are
  outside the walk), a name already bound in that scope (the rename would
  shadow), a position the walk does not bind, and a non-identifier. `--apply`
  writes; without it the command prints `line: old -> new`. The project-wide
  lexical `rename` command is unchanged and still the right tool for an `item`.
  See 10.306, 10.308, 10.314.
- **10.314** Completion answers with the names the cursor can mean, not just the
  ones the file declares. `_scoped_completion_items()` takes the enclosing
  `FnDecl` from the span chain, then lists the bindings whose owning scope is
  that function and whose declaration precedes the cursor, each carrying
  `local: i64` (or `parameter`/`catch name`/`type parameter`) detail; module
  symbols and snippets follow. One limit is stated: scopes record their parent
  and owner but not their line extent, so a `let` whose block has closed can
  still be offered. An extra suggestion costs a keystroke; dropping a live name
  would be a wrong answer, so the approximation leans outward. See 10.306,
  10.309, 11.82.
- **10.309** Hover on a name the scope walk binds answers three things and
  admits when it cannot answer the second: the declaration it would be written
  as (`let x: i64`), the kind of binder (`local`, `param`, `catch`, …), and the
  function the binder lives in, plus the declaration's line and column. The type
  comes from the `let` or parameter annotation the `Binding` now carries, not
  from inference, so an unannotated `let x = 1;` says `no type annotation; the
  type is whatever codegen infers` rather than guessing `i64`. A pattern that
  binds more than one name drops the annotation (`let (a, b): (i64, i64) = p;`
  states the tuple's type, not `a`'s), and an `item` still uses its `Symbol`
  card — hover does not grow a second, weaker description of a function. See
  10.306, 10.308, 11.81.
- **10.308** `compiler/analysis/spans.py` maps a text offset to the node, and the
  binding, it lands on. `offset_of()`/`position_of()` convert between a one-based
  `(line, column)` and a character offset — characters, not bytes and not UTF-16
  units, so a line holding CJK text keeps its columns; `spans()` lists every node
  the parser gave a span to, and `innermost_at()`/`chain_at()` answer the
  smallest containing node and the enclosing chain. `binding_at_offset()` matches
  the *name's* extent, not the declaration node's span: a function's span runs
  from `fn` to its closing brace, so span containment would answer the function
  for a cursor sitting on a local. Two limits are stated: a node the parser left
  without a span is reachable only through its `(line, col)`, and a name spelled
  inside a `Path` or a macro payload is not a binding of this walk (10.305).
  Absolute spans stay in the AST; only `Located.start`/`end` cross this seam, so
  an edit must still be spliced and re-checked by its caller.
- **10.307** A loop used as a value (`let x = for i in 0..3 { i };`, the same
  for `while`, `while let` and `loop`) is refused by the c99 lane with
  `a loop used as a value`, naming the binding. The reference types a loop as
  `()`, so such a program is already `E003` there; the c99 lane used to take that
  `()` into the C declaration and print `void x = ({ ... })`, which no C compiler
  accepts. The refusal is the lane's own (there is no unit value to store), not a
  claim that the program is well typed.
- **10.306** The same walk answers which binding a resolving identifier means.
  `compiler/analysis/scope.py` records one `Binding` per binder — module
  declaration (`item`), parameter (`param`), type parameter (`generic`), `catch`
  handler name (`catch`), and every `let`/`for`/`match` arm/`if let`/`while let`/
  `guard let` binder (`local`) — and appends to it every `Ident` the walk resolves
  to it, so a shadowed name is two bindings with disjoint use lists rather than
  one name. `bindings()` returns them and `binding_at(line, column)` answers a
  1-based position, which is what the language server asks: `definition` on a
  local goes to its binder, `references` lists exactly that binding's uses, and
  `rename` rewrites only the binding under the cursor. Two limits are stated
  rather than hidden: an `item` binding's uses exclude `Path` segments, so an
  item rename keeps the lexical, whole-file behaviour; and a `mod` member is not
  a binding of this walk, because namespacing owns that resolution. See 10.305,
  11.80.
- **10.305** The scope walk behind the python lane's identifier check reads the
  parsed tree, so three surfaces are outside it by construction: a braced
  macro's payload, which `MacroCall.args` carries as token text (`select!` arms,
  and any user macro with a `{}` body); a `Path` (`A::B`, `std::fs::read`),
  which the namespace pass answers and the scope chain does not; and a type
  position, which is a separate namespace and is not read at all. A name a later
  pass rewrites keeps the older, program-wide answer, so the check can only
  refuse more than before. The walk also says which binding a resolving `Ident`
  refers to (10.306); the two answers come from one traversal, so a refusal and a
  rename cannot disagree about which scope they mean.
  refuse more than before. Nothing here is a rename: the walk says which `Ident`
  resolves to nothing, not which binding a resolving one refers to.
- **10.310** `lint --fix` MUST rewrite only the findings it can prove: an
  unused `let` whose initialiser is built from literals only is deleted, and an
  `inline-hint` gains `#[inline]` above its function. An initialiser that names
  a binding or calls a function MUST be refused by name, because deleting it
  could change drop order, ownership or a side effect. Shadowing, an unhygienic
  capture and an uncalled function have no rewrite and MUST be refused rather
  than guessed. The edited file MUST parse and check before it is written; a
  refused file MUST stay byte-identical.
- **10.311** `refactor --apply` MUST rewrite an extract-function candidate and
  nothing else. The repeated block MUST declare every name it uses (after
  string literals and comments are removed from the scan, so a string is never
  read as a free name), MUST not contain `return`, `break` or `continue`, MUST
  be one statement per line, and MUST hold the same text at every occurrence.
  Every occurrence becomes a call and one function is appended. The edited file
  MUST pass the language server's own document check before it is written. A
  loop-to-for suggestion stays read-only because the rewrite needs the loop's
  entry value and a proof that the counter is not read afterwards.
- **10.312** `visualizer --export svg FILE --out PATH` MUST write a static tree
  drawing: one column per leaf, one row per depth, a cap of 240 drawn nodes,
  and a footer that says when the tree was cut and that no program ran. A
  source that does not parse MUST be refused with exit 1 and MUST write no
  file. `visualizer --diff BEFORE AFTER --out PATH` MUST write the AST diff
  page for the two programs in one page. `visualizer --explain FILE --out PATH`
  MUST pair each diagnostic with the nodes on its line and MUST say so when the
  program has no diagnostic. These exports are static: they need no
  JavaScript, no server and no PNG rasteriser.
- **10.313** `debug` MUST expose the hooks a recorded session needs:
  `--break-on-panic` stops on the frame that raised a runtime failure,
  `--watch-locals` renders a local when a line changes it, `--trace-calls` logs
  entry and return with depth, `--profile` reports cProfile timings, and
  `--record FILE` writes a JSONL trace that `--replay FILE` renders without
  running the program again. The python backend MUST stamp each generated
  declaration with the `.poly` line it came from and expose the mapping as
  `last_source_map` (`api/source_map.py`), so a stop and a runtime failure name
  the line the writer typed; a backend without a map MUST say so in the banner
  rather than show a wrong source line. `repl --backend native` MUST accept
  declarations and statements, rebuild one translation unit after each line,
  and print a bare expression's value; its diagnostics MUST name the line the
  user typed.
- **10.304** Method lookup on the python lane follows `impl Deref` one step at
  a time, up to four: a call whose receiver type does not declare the name is
  resolved on the `Target` the program wrote, and a name the receiver type does
  declare keeps precedence, so `w.push(4)` on a wrapper over `Vec<i64>` mutates
  the vector while a wrapper that defines its own `len` still answers its own.
  The step is written into the tree as `*w` before dispatch, so the Vec, String
  and container predicates see the type lookup would have used rather than a
  name they cannot resolve; an index expression reads through the same step, so
  `w[3]` indexes the target. Coercion at a call site is still not modelled.
- **10.303** The python lane lowers a labelled block to a one-shot
  `while True` whose result slot and exit flag live in fresh names; a
  `return 'name value` assigns the slot and breaks through the existing
  `_break_statements` path, so every loop and nested block scope on the way out
  emits its own `_scope_drop` before the break. The native lane emits Rust's
  own `'name: { ... }` block and `break 'name value`, which gives the same
  scope-exit drops from rustc rather than a parallel cleanup list. Neither lane
  creates a closure, so the exit cannot cross a function boundary and the parser
  rejects that shape before either backend runs. See 8.23.45.



- **10.246** Higher-ranked bounds MUST parse as `for<'a, 'b> Fn(...) -> ...` on a generic parameter, in the angle-bracket or the `where` spelling, and MUST be validated before lowering: every binder MUST occur in the `Fn` parameter or return type, a duplicate binder is `E003`, and a non-call-trait inner type is `E001`. The `Fn`/`FnMut`/`FnOnce` sugar MUST preserve parameter and return types. Monomorphization MUST erase the lifetime binders; there is no runtime higher-ranked value; the callable-trait lowering itself is 10.251.
- **10.247** An associated type in a trait MAY declare parameters, as in `type Item<'a, T>;`, and an impl MAY bind the same shape in `type Item<'a, T> = &'a T;`. Parameter names and kinds (`lifetime`, `type`) MUST survive parsing, duplicate names are `E003`, and substitution with a missing argument is `E006`. The canonical signature is `type Item<'a, T> = &'a T`; lowering erases the parameters, so a GAT is a checked type-level declaration, not a separate runtime representation.
- **10.249** An enum MAY carry `#[non_exhaustive]`. The attribute MUST survive parsing on `EnumDecl.attributes`, and the Rust backend MUST emit `#[non_exhaustive]` on the generated enum. Same-crate matches remain exhaustive by rustc's own rule; the attribute becomes a cross-crate construction/match restriction, not a language-level wildcard requirement. The Python and Zig lowerings record the attribute but do not invent a crate boundary, so they claim no extra runtime check.
- **10.250** `Iterator::map` MUST be lazy: `v.iter().map(|x| f(x))` builds an iterator whose closure runs only when the chain is consumed, and `.collect()` materializes a `Vec`. The Python backend lowers a non-Option iterator map to a generator expression; the Rust backend keeps `.map(...)` without an eager `.collect::<Vec<_>>()` and adds one when `.collect()` is written. A direct `Vec::map` on a vector binding stays the eager list/`Vec` operation it was, so the two spellings do not silently converge.
- **10.283** Iterator helpers MUST answer a value, not a host object:
  `take(n)` MUST pull at most `n` elements from a chain or a list and stop
  reading the source once full, `drop(n)` MUST discard the first `n` and
  answer the rest, and `to_array()` MUST materialise the whole chain. A count
  below zero or past the ends MUST clamp rather than raise. All three answer
  a `Vec`, so a following `.collect()` is redundant but harmless. On the
  native lane `take(n)` keeps Rust's lazy iterator and therefore expects a
  `.collect()`; `drop` and `to_array` MUST be refused by name there, because
  they materialise and `std` has no such member. `encode_uri_component`
  and `decode_uri_component` MUST quote and unquote every reserved
  character for a single path segment or query value; `encode_uri` and
  `decode_uri` MUST leave the delimiters that structure a URI (`/ : ? # [ ]
  @ ! $ & ' ( ) * + , ; =`) literal. All four answer `String`.
- **10.284** Data, bytes and errors get names of their own. `json::parse(text)`
  MUST answer `Result<Json, String>` rather than throw or leak a host dict;
  the `Json` node carries the seven JSON kinds and one checked accessor per
  question — `is_null`/`is_bool`/`is_number`/`is_string`/`is_array`/`is_object`,
  `as_str`/`as_bool`/`as_i64`/`as_f64`, `get(key)` and `at(index)` (each
  answering `Option<Json>`), `keys()`, `len()` and `to_string()`. Asking an
  object for `at` or a string for `get` MUST answer `None`, never the wrong
  shape. `json::stringify(value)` MUST accept a `Json` node or a plain
  `HashMap`/`Vec`/scalar and answer `String`; `Json` is a writable annotation
  type. `ArrayBuffer::new(n)` MUST allocate `n` bytes with indexed read and
  write in `0..=255`, and `DataView::new(buffer)` MUST offer
  `get`/`set`{`u8`,`i8`,`u16`,`i16`,`u32`,`i32`,`u64`,`i64`,`f32`,`f64`}
  with a byte `offset`, little-endian, keeping each width's signedness. `Error::new(msg)`
  and `TypeError`/`RangeError`/`SyntaxError`/`ReferenceError`/`EvalError`/
  `URIError::new(msg)` MUST answer a value with `message()`, `name()` and
  `to_string()` — a name and a message, not a thrown exception. The
  JavaScript container spellings `Map`, `Set` and `Array` MUST denote
  `HashMap`, `HashSet` and `Vec` — same type, same methods, one alias resolved
  in the parser — so `Map::new()` compiles and the native lane emits
  `HashMap::new()`. On the native lane `json::parse`, `json::stringify`,
  `ArrayBuffer::new`, `DataView::new`, `Buffer::new` and the seven error
- **10.285** The numeric surface above MUST answer the same values on every
  lane that can build it: the `f64`/`f32` constants are translation-time
  literals with the golden digits, `round` is half-up (`floor(x + 0.5)`) on
  every lane rather than C's half-away-from-zero, and a 1-ulp difference in a
  root stays acceptable under the matrix tolerance (`isclose(rel_tol=1e-9)`).
  The cross-backend matrix (`make matrix`, `tools/matrix_runner.py`) makes the
  python lane the golden set, compares every buildable lane call by call, and
  treats a lane that cannot express a case as *unsupported* — never as a pass —
  with `--strict` requiring an `EX-nnn` id from `docs/backend-exclusions.md`
  before a skip is legal. A lane whose generated-artifact cache is unwritable
  MUST fail as that lane's error, not as a hidden "unsupported" verdict.
- **10.251** Generic parameters bounded by `Fn`, `FnMut` or `FnOnce` MUST stay generic through monomorphization instead of being defaulted to `i64`. The Rust backend emits `fn f<F>(...) where F: Fn(A) -> B` (and the `FnMut`/`FnOnce` spellings), so the closure is a real callable argument; the Python backend keeps its dynamic callable. `for<'a> Fn(&'a T)` bounds lower to `for<'a> Fn(&'a T)`. The C99 and WASM lowerings do not represent generic callables and MUST report their existing unsupported-construct error rather than claim support.
- **10.252** `Box<dyn A + B>` MUST parse as one `TypeDynTrait` carrying both bounds and display as `Box<dyn A + B>`; a repeated bound is a parse error (E001). The Python backend builds one method table from every bound, and C99/Zig emit one merged vtable named `pg_dyn_A__B` / `DynA__B` with one slot per distinct method. A concrete type must implement every bound before `Box::new` is accepted. A method name declared by two bounds is ambiguous and MUST be rejected (E003), because a `dyn A + B` value has no upcast to choose an implementation. Native and WASM have no trait-object lowering and keep their existing unsupported-construct errors.
- **10.253** `#[repr(C)]` selects a declaration-order layout without promising a full ABI: Rust emits `#[repr(C)]`, C99 already lays fields in declaration order, and Zig emits `extern struct`. The attribute is lowered only on a concrete struct; a generic one is rejected because layout depends on the instantiation. `#[repr(packed)]` reuses the same declaration-order rule with no padding: Rust emits `#[repr(C, packed)]`, C99 adds `__attribute__((packed))`, and Zig uses its `packed struct`; only integer and bool fields are accepted, because floats and pointers have no byte contract here. Python has no field-offset consumer and keeps its dict, so both attributes are metadata there. `#[repr(transparent)]` remains the stricter single-field check in 8.23.7 and is not combined with `#[repr(C)]` emission. See 8.23.12.
- **10.254** The diagnostic language follows the message language (10.120), which defaults to English: a reader who never passes a flag sees the compiler's own block, and `--lang zh-Hant` asks for the Chinese frame. The localisation happens where the block is printed, so `api.diag_lang` composes the head from the catalog's `code.EXXX.title|meaning|tip` and appends the compiler's own English sentence under `原文`; nothing at a raise site is rewritten, which keeps exception text, `--json` and LSP diagnostics on the English contract that the tests and editors already consume. The compiler's block is the byte-for-byte default, and any language with a catalog but no envelope falls back to that whole block instead of a half-translated frame. `--lang` is the primary switch and sits on `explain`, `check`, `run`, `build` and `fix`; `POLYGLOT_LANG` sets the same choice for a shell, and the flag wins over it. See 8.23.13 and 10.120.
- **8.23.14** A `union` declaration MUST give every field the same storage: writing one field and reading another reinterprets the same bytes, so the backends agree on bits rather than on fields. Fields MUST be scalars (integers, `f64`, `bool`) because only those have a byte-for-byte contract every backend can honour; a union MUST NOT be generic (one symbol, one layout) and MUST declare at least one field. A union literal names exactly one field. Python keeps the bytes in a `bytearray` and reads them back with `struct`, C99 emits a `typedef union`, Zig an `extern union`, Rust a `#[repr(C)] pub union` whose field reads and writes are wrapped in `unsafe` because Rust cannot prove the stored type. A union value MUST NOT cross the Python module boundary on a native backend: C99 leaves such a function out of its `ctypes` binding (the symbol stays callable from C) and Rust refuses the signature, because pyo3 has no union conversion. The wasm backend has no byte-addressable overlapping storage and MUST refuse the declaration outright rather than read the wrong field offset. See 10.255.
- **8.23.15** `#[no_mangle]` and `extern "C"` MUST both mean "this symbol belongs to the C ABI": the name is emitted verbatim, so another translation unit can call it. C99 drops its `pg_` prefix, Zig emits `export fn ... callconv(.c)`, and Rust emits `#[no_mangle] pub extern "C" fn`. A declaration with a body is an export; an `extern "C" fn` with no body is a foreign declaration, emitted as a bare prototype (C99), `extern fn ... callconv(.c)` (Zig) or an `unsafe extern "C"` block (Rust) and resolved by the host at load time; calls to it are `unsafe` in Rust, as they are in C. The Python backend has no linker, so it type-checks the call against the declared arity and then raises at run time rather than inventing a body, and the wasm backend has no linker either, so it refuses both a foreign declaration and a C-ABI export at the declaration; `#[no_mangle]` there is metadata and changes nothing. Two functions MUST NOT claim one C symbol, and a generic function MUST NOT be a C export, because one symbol has one signature. See 10.256.
- **8.23.16** `Condvar::new()`/`wait(guard)`/`notify_one()`/`notify_all()` MUST be the only condition-variable surface, and `wait` MUST take and return the guard of a `Mutex<T>`, releasing the mutex while the thread is parked: a wait that kept the lock would make the pairing deadlock by construction. A notification MUST NOT be lost when no thread is waiting; the next `wait` consumes it and returns immediately. The python and native backends implement this, and a notification that arrives before the wait is what makes their behaviour identical without a real scheduler. The other three backends MUST refuse `Condvar` where the construct appears, naming the thread layer instead of failing inside the toolchain. See 10.257.
- **8.23.17** `Vector<T, N>` and `Mask<N>` MUST be the lane surface: a fixed number of scalar lanes with one mask bit per lane, and the lane count MUST be a value, not a type, so `Vector<f64, 4>` names four lanes of one type. A binding of a lane type MUST write the annotation, because the element type and the width both come from the annotation and `Vector::splat(1.0)` cannot infer either. The operations MUST be the eleven static calls `Vector::{splat, add, sub, mul, lt, gt, eq}` and `Mask::{select, any, all, count}`, dispatched by path rather than by method so no struct method can collide with them; lane reads and writes use the existing index and assignment forms (`v[i]`, `v[i] = x`). `Mask::select(m, a, b)` takes the value for a set lane from the first argument. The python and native backends implement this and MUST agree lane for lane; the c99, zig and wasm backends MUST refuse the type by name, zig pointing at the `SimdN<T>` intrinsics of its opt-in mode (8.12.8). Masked loads and stores over memory are deliberately NOT part of this surface: a `ptr` does not promise contiguous element layout, so a masked access could not state which lanes it touched. See 10.259.
- **8.23.18** `asm!("template", [outputs], [inputs], [clobbers])` MUST be the inline-assembly surface, and all four parts MUST be written: a forgotten clobber list is a compile error, never an assumption that the template touches nothing. The template MUST be AT&T syntax with `{k}` placeholders numbered outputs first and inputs after, and every output MUST carry read-write semantics, so `add {1}, {0}` is meaningful without an extra keyword. A clobber MUST be `cc` or `memory`: a named register would let the template destroy the register the compiler chose for another operand. A call MUST NOT name more than eight operands, because the host assembler would spill them and the language cannot say which register it chose, and an output MUST be a bound name rather than an expression. The c99, zig and native backends MUST run the same sentence with their own spelling (`%k` and `__asm__ volatile` on gcc, `%[ok]`/`%[ik]` and a clobber struct on zig, `{k}` and `options(att_syntax)` on rust); the python and wasm backends MUST refuse the call by name, because neither owns a register file. Because the template is the caller's text, the dialect belongs to the target rather than to the compiler: a backend whose host assembler does not read AT&T (aarch64 has no such mode) MUST refuse the call by name too, naming the host, since there is nothing to translate. See 10.260.
- **8.23.19** `#[derive(...)]` MUST accept exactly `Copy`, `Debug`, `Clone`, `PartialEq`, `Eq`, `Hash` and `Ord`, and MUST refuse every other name at the attribute with that list. `Hash` and `Ord` require fields with a hash and a total order, so a field MUST be `i64`, `bool`, `String`, `PhantomData`, or a struct that itself derives the same trait; `f64` MUST be refused because `NaN` breaks equality and order alike. `Ord` implies `PartialEq`, `Eq` and `PartialOrd`, and `Eq` implies `PartialEq`. A trait the program also implements by hand MUST be dropped from the derive rather than duplicated, because two implementations of one trait are a compile error: the written method is what runs on every backend — `.clone()` calls the written `clone`, `{:?}` prints the written `to_debug`, and a derived `Hash` fills in only when no `hash` method is written. A written `impl Debug` MUST return `String` from `to_debug` and becomes the host's debug formatting: a real `Debug` implementation on Rust, `__repr__` and `_rust_debug` on Python. See 10.261.
- **8.23.28** The float special values MUST be nameable and testable: `f64::NAN`,
  `f64::INFINITY`, `f64::NEG_INFINITY`, `f64::EPSILON`, `f64::MAX` and
  `f64::MIN` MUST be constants, and `is_nan()`, `is_infinite()` and
  `is_finite()` MUST answer for a float value without a comparison, because
  `NaN == NaN` is false and cannot be used to ask the question. A constant MUST
  be folded at translation time, so nothing about infinity reaches the runtime
  as an object. Printing is unchanged: `nan` and `inf` are the text, `NaN`
  compares unequal to itself, and `f64::NEG_INFINITY < f64::INFINITY` is true.
  The python lane lowers the three predicates to helpers; the native lane emits
  the same method names, which Rust defines on `f64`. See 10.271.
- **8.23.29** Three containers MUST exist: `LinkedList`, `FrozenSet` and
  `BitSet`. `LinkedList` MUST offer `push_back`, `push_front`, `pop_back`,
  `pop_front`, `front`, `back`, `contains`, `remove`, `extend`, `clear`, `len`,
  `is_empty` and `iter`, with the four reading operations returning `Option`,
  and MUST NOT offer indexed access, because the real container has none.
  `FrozenSet` MUST be immutable and therefore hashable, built by
  `HashSet::freeze()` or `FrozenSet::from_vec(vec![..])`, offering `contains`,
  `len`, `is_empty`, `iter`, `union`, `intersection`, `difference`, and equality
  by contents. `BitSet` MUST be a set of non-negative indices: `set`, `insert`,
  `remove`, `clear_bit`, `test`, `contains`, `count`, `clear`, `is_empty` and
  ascending `iter`, where the count is the number of set bits. The python lane
  implements all three; the native lane lowers `LinkedList` to
  `std::collections::LinkedList` and refuses `FrozenSet`, `BitSet` and
  `freeze()` by name with `E007`, because Rust's std has no frozen set and a
  `HashSet` key would not compile. See 10.272.
- **8.23.30** `a..<b` MUST parse as the half-open range wherever `..` parses:
  in `for`, in a pattern and in an expression. It is the explicit spelling of
  `..`, which stays half-open, while `..=` remains inclusive; only the adjacent
  spelling counts, so a later comparison is never read as a range end.
  An argument-less `count()` on a range MUST be its length, not python's
  two-argument `range.count`, and `len()` stays the same number. See 10.273.
- **8.23.31** `f"..{expr}.."` MUST splice values into a string. A hole is an
  expression, lexed and parsed with the normal rules, so a call, an operator and
  a nested string all work inside it; `{{` and `}}` are literal braces; a value
  renders as `print` renders it, so a bool is `true` or `false` and not Python's
  `True`. The literal MUST lower to ordinary string concatenation of literal
  pieces and formatted holes, so no backend needs a new expression node: the
  python lane calls `_fmt`, and the native lane emits `format!("{}", ..)`.
  Format specifications (`{x:>5}`) are not part of this surface and are rejected
  as a hole that does not parse. The zig and wasm lanes refuse a hole by name,
  since neither has a rendering that would keep a bool spelled the same. See
  10.274.
- **8.23.32** A method call MUST be allowed directly on an integer literal:
  `42.to_string()` MUST lex as the integer `42`, a `.` and the name, not as the
  float literal `42.` followed by a stray name, because the latter made a
  perfectly ordinary call `E003 expected RPAREN`. A fractional part is therefore
  read only when the `.` is not followed by another `.` and not followed by an
  identifier start, so `1..5` stays a range, `42.to_string()` is a call, and
  `1.` still reads as a float because nothing follows it. See 10.275.
- **8.23.33** Exceptions MUST be declarable and catchable: `exception Name { field:
  Type, .. }` MUST declare at least one field, constructing one MUST be an
  ordinary struct literal, `raise expr;` MUST leave the frame, and
  `catch { .. } handle name: T { .. }` MUST run the body and catch only a
  declared exception type, with the handler binding the value so `e.field`
  reads. A `raise` inside a handler MUST chain: `e.cause()` returns the
  exception that was being handled, which python already records as
  `__context__`, so no extra plumbing is invented. Rethrowing a caught value is
  `raise e;`. An exception that escapes MUST be reported as `E002` at the line
  and column of the `raise`, which is the same position the `panic` block now
  carries, replacing `at: <unknown>`. The python lane implements this surface; a
  native, zig, wasm or c99 lane MUST refuse the declaration, the `raise` or the
  `catch` by name instead of failing inside its toolchain. See 10.276.
- **8.23.34** `transpose()` MUST move the nesting in both directions:
  `Option<Result<T, E>>` to `Result<Option<T>, E>` and back, with the four
  outcomes `Ok(Some(x))`, `Ok(None)`, `Some(Ok(x))` and `None`. A value whose
  inner type is the wrong shape MUST be refused at the call with a message
  naming the expected nesting, not with a `TypeError` from an attribute read.
  See 10.277.
- **8.23.35** A `static` item MUST declare storage, not a constant:
  `static LIMIT: i64 = 10;` is readable as a module global from any function,
  and `static mut COUNTER: i64 = 0;` MUST be assignable from any function,
  including one nested below `main`, with each write visible to every later
  read. A `static` MUST NOT be folded as a compile-time constant even when its
  initialiser is a literal, because a `static mut` value changes at run time.
  A `static mut` MUST be lowered as mutable storage on the python, native and
  c99 lanes: python keeps the `_StaticBox` slot, native wraps it in a
  `std::sync::Mutex<T>` and reads through a copy helper, and c99 emits a
  file-scope `static` object rather than `static const`. The language does not
  require `unsafe` to write one; the native `Mutex` makes the write sound, and
  the python and c99 lanes assume single-threaded use. zig refuses it with a
  named `ZigUnsupportedError` and wasm reports the global it cannot resolve.
  See 10.278.
- **8.23.36** `move |args| body` MUST parse wherever `|args| body` parses, with
  or without parameter types, and MUST capture by value at creation: a later
  write to the captured binding MUST be invisible inside the closure, while the
  binding itself MUST stay readable outside it. A closure without `move` keeps
  capturing the variable itself, so it sees later writes. See 10.279.
- **8.23.37** `BinaryHeap<T>` MUST be a max-heap: `push` inserts, `pop` removes
  and returns the greatest element, `peek` reads it without removing it, and
  both answer `Option` — an empty heap is `None`, never a failure. `len`,
  `is_empty`, `clear` and `into_sorted_vec` MUST agree with the other
  containers, and `into_sorted_vec` MUST sort ascending. `BTreeMap` MUST stay
  ordered: `keys`, `values` and `iter` follow key order, not insertion order.
  See 10.280.
- **8.23.38** `static CACHE: OnceLock<T> = OnceLock::new();` MUST declare a
  static cell, `get_or_init(|| body)` MUST run its initialiser at most once —
  the first value is kept and returned by every later call — and `get()` MUST
  answer `Option<T>`, `None` before initialisation. See 10.281.
- **8.23.39** A scalar borrow MUST cross a function boundary as a real pointer.
  `fn inc(r: &mut i64)` MUST write the caller's binding, and `fn add_one(r: &i64)`
  MUST read it, on both the python and c99 lanes; a struct pattern MUST lower
  on c99 even when a field is itself a struct pattern, a field is bound with
  `name @ subpattern`, or alternatives join with `|`, and a nested guard MUST
  see the outer and inner bindings. A `fn(A) -> R` type MUST lower on c99 as a
  C function pointer, both as a parameter (`apply(double, 5)`) and as a local
  (`let f: fn(i64) -> i64 = double; f(5)`). `std::cmp::max` and
  `std::cmp::min` MUST lower on c99 as value comparisons over the two arguments. See 10.295.
- **8.23.40** `yield expr;` MUST suspend the current generator frame and hand `expr` to the caller; `yield;` MUST suspend and hand unit. A function whose body contains `yield` MUST compile to a real generator on the python lane, so a call returns an iterable and `for value in f()` consumes the yielded values, with no hand-written `next()` and no state machine in the source. The node MUST parse in expression position as well as statement position. A generator MUST annotate its return type as `Iterator<T>` (or `Generator<T>`); the type checker reports `E003` when a yielding function has any other return type, and `yield;` uses `Iterator<()>`. The checker also unifies every `yield` value with `T`, and every `send` argument with `T`; a mismatch is reported as `E001`, and a `send` with the wrong arity as `E003`. A `send` lexically earlier than every `resume` on the same handle is reported as `E003`, because no executed path can have reached a suspension point. The native, c99, zig and wasm backends MUST compile a yielding function to a real generator with real suspension points, as specified in 10.301; emitting an ordinary function would drop the suspension. Async generators (`yield` inside `async fn`) are not part of this clause. See 10.297 and 10.301.
- **8.23.41** A `let` without a type annotation MUST take its type from the initializer; `let mut x;` MUST take it from the first assignment; every later `x = ...` and `x += ...` MUST unify with that same type, and a conflict MUST be reported as `E003` with the expected type first (`expected i64, found String`). Binary operands MUST unify too, so `1 + "s"` is the same `E003` before translation. Function parameters and return types stay explicit: this clause infers local bindings, not signatures, and it does not add let-generalization.
- **8.23.42** A local `let` that is not `mut`, has no annotation and whose value is a closure MUST be generalized over the type variables that remain free after removing those free in the surrounding environment, and every use of that name MUST instantiate the scheme with fresh variables. `let id = |x| x;` therefore accepts `id(1)` and `id("s")` in the same body. `let mut id = ...` and `let id: fn(i64) -> i64 = ...` stay monomorphic. This is rank-1 let-generalization only: there is no top-level generalization, no rank-N, and no generalization of non-closure values.
- **8.23.44** A list comprehension `[head for pattern in source if condition ...]` MUST evaluate as `source.filter(|pattern| condition).map(|pattern| head)` for one `for` clause, with each `if` clause applied in source order. A second `for` clause MUST map the outer pipeline to an inner pipeline and flatten one level, so `[f(x, y) for x in xs for y in ys]` visits every pair. The source is consumed like a `for` loop; reusing the same binding afterwards is the ordinary use-after-move `E009`, and `.clone()` is the documented escape. A dictionary comprehension `{key => value for ...}` MUST use the same clause rules and insert each pair into a `HashMap`, with a later duplicate key replacing the earlier value. A bare variable used as a dictionary key MUST be cloned before the value expression runs, so `{w => w.len() for w in words}` does not move `w` out from under the value. The python and native lanes MUST lower both forms. C99 and WASM MUST refuse them with `E003` rather than silently dropping the iteration; Zig is outside the claimed subset and fails at `build-lib`, so it makes no `E003` promise here. See 10.302.

- **8.23.45** A block MAY be named with a label, `'name: { ... }`, and the label becomes a value-carrying exit: `return 'name value` leaves that block and yields `value`, without returning from the enclosing function. The normal tail of the block and every `return 'name` exit MUST unify to one type; a disagreement is `E003`. `return 'name;` carries unit and therefore MUST NOT mix with a value-carrying exit. Every scope crossed by the exit MUST run its drops before the block result is produced. A label MUST name an enclosing labelled block in the same closure: an unknown name is `E003`, `return` across a closure boundary is `E003`, and a loop label is not a valid target. Labels nest and shadow by the ordinary lexical rule. Labelled blocks are expressions, so they may appear as a `let` initializer, an assignment value, a function tail, a match/if branch tail, or a statement; both the python and native lanes lower all of these positions. See 10.303.
- **8.23.43** A function that can suspend MUST be plannable as a suspend frame before any native lane emits it. The plan uses a `u32` program counter (`0` is the entry state, every `yield`/`await` takes `1..N`), the tags `Ready`, `Suspended`, `Completed` and `Panicked`, a per-function locals struct, and one input/output slot. The ownership surface is `Pin<Box<SuspendFrame<Out, In>>>`; a frame may outlive the caller's stack and may refer to its own locals, so it MUST NOT be a movable stack value. Only values read *after* a suspension are captured: a value read solely to compute the suspended expression stays on the ordinary stack, and a value defined after the suspension is not captured. `yield` and `await` share this contract.

- **10.301** Native `yield` emission MUST preserve the generator's own
  suspension points. c99 emits a stackful coroutine with three explicit
  platform paths: POSIX `ucontext` with a 512 KiB frame stack after an `mmap`
  guard page, Win32 fibers created with `CreateFiber`, and on macOS a
  pthread-backed two-phase coroutine instead of the deprecated `ucontext`.
  A failed context switch marks the frame done rather than swapping into a
  broken context. The thread carrier MUST count its handshake
  (`produced`/`taken`/`resumed`) instead of toggling a pending/ack flag: a
  thread keeps running as soon as its value is taken, so a `yield` that
  returns as soon as the value is read would let `let v = yield x;` observe a
  `sent` the caller has not written yet, and a `send(7)` would arrive one
  step late. A `yield` MUST return only after the caller has both taken this
  value and staged the next resume (`resumed > produced`), which is the
  suspension the `swapcontext` paths give for free. c99, zig and python expose `pg_gen_next`/`pg_gen_send`/
  `pg_gen_resume` (or `_gen_resume`/`_gen_send`) returning `Option<T>`.
  The c99 and zig generator wrappers are typed: `i64`, `f64`, `bool` and
  `String` elements are carried over a 64-bit slot with explicit bit-punning,
  so `resume` and `send` answer `Option<T>` for that same `T`. zig emits one
  frame struct per generator holding its locals and a `pc`, plus a `step`
  function that switches on that `pc`: `yield` stores its value on the generator
  and returns, `resume` re-enters the switch, and `while`/`loop`/`if`/`for` are
  compiled into states, so `break` frees the generator it leaves and
  `continue` jumps to the loop head. The emitted source therefore contains no
  architecture-specific code — no naked assembly, no register save, no
  `mprotect` guard page — and builds on every target Zig can emit, not only
  x86-64 Linux. `yield` in an expression position, `yield from` as a `let`
  initialiser, `defer`, a nested `item` and a `for` over a non-generator are
  refused by name rather than miscompiled. zig prints through a hand-written
  fd writer rather than `std.debug.print`, so the shared object imports no
  libc symbols beyond `write`, `mmap`/`munmap`, `memcpy`, `memset` and `exit`.
  The graph build path still forwards `link_libc` for explicitness.
  The wasm lane lowers a generator to a suspended frame: offset 0 is the pc,
  offset 4 the step-table index, offset 8 the value/sent slot, and every WAT
  local has an eight-byte slot from offset 16. `__gen_step` dispatches through
  a `call_indirect` table, so a `for` loop advances exactly one `yield` and an
  infinite generator is observable through `break`; leaving a `for` early
  frees the generator frame. `resume`/`send` write an `Option` into a static
  sixteen-byte cell owned by the call site, so repeated calls do not allocate
  and two live results from different sites do not alias. A `match` on that
  handle lowers a tag test plus a value load, and both `Some` and `None` arms
  accept arbitrary expressions and blocks, not only a bound identifier or
  `0`.   `yield from` forwards the caller's `send` into the delegated frame on c99,
  zig, wasm and native. The native Rust lane lowers a generator to a
  thread-backed `PolyglotGenerator<T>` carrier with two rendezvous channels:
  `resume`/`send` wake the worker and each `yield` blocks it until the next
  step; `yield from` drives the child's `resume`/`send` loop. Element types are
  `Send + Default` owned types (`i64`, `f64`, `bool`, `String`, `Vec<T>`);
  tuple elements, generic generators and generator methods are refused by
  name, and generator functions stay Rust-side (not `#[pyfunction]` exports).
  The wasm lane supports `i64`, `f64`, `bool`, `String` and tuple-of-`i64`
  generator elements. Async generators are accepted by the type checker and
  run on the python lane.


- **8.23.27** Six surfaces MUST agree across the lanes: a `try { ... }` block,
  a `const fn`, a tuple rest pattern, `VecDeque`, and the derive list must
  behave the same way wherever they are lowered or refused. `try { stmt* tail? }`
  MUST be an expression of `Result<T, E>` whose `?` binds to that block and not
  to the enclosing function; the tail MUST be used as the block's value when it
  is already a `Result`, so `try { Ok(1) }` is `Ok(1)` and not `Ok(Ok(1))`, and
  `return`, `break` and `continue` inside it MUST be refused by name because a
  block expression cannot leave a frame. `const fn` MUST parse, MUST keep its
  qualifier on the native lane, and a call whose arguments are all literals
  MUST be folded at translation time — in the generated source, not at run time.
  `(a, ..rest)` MUST bind `rest` to the remaining elements, and an element after
  the rest MUST read from the end. `VecDeque` MUST be a real queue on the python
  and native lanes and MUST be refused by name on c99, zig and wasm. A
  comparison that needs `Ord`, or a map key that needs `Hash`, MUST be `E001`
  naming the derive, because the python lane no longer answers a bare
  `TypeError` at run time; a hand-written `impl Ord`/`impl Hash` does NOT
  provide the operators, and is refused by that name too. See 10.270.
- **8.23.26** `polyglot test --generate` MUST be able to run a case it cannot
  interrupt: with `--timeout SECONDS` the cases MUST run in child processes, a
  shard that misses the deadline MUST be killed with its process group and
  reported as a timeout, and the command MUST exit non-zero. A looping or
  recursive function MUST stay skipped when no deadline exists, and MUST be
  probed when one does, because the deadline is what makes the probe honest.
  `--parallel N` MUST produce exactly the output of a serial run, including the
  order of failures, and a source error MUST still print the checker's five-line
  diagnostic rather than a child's exit code. See 10.269.
- **8.23.25** `*value` MUST project a user type through its `impl Deref`, so a
  wrapper whose `Target` is `i64` reads as `i64` under the operator instead of
  reading as itself. A reference MUST keep dereferencing to its referent, and
  the runtime wrappers the lane owns (`Rc`, `Cell`/`Mutex` guards, `Pin`,
  `ManuallyDrop`) MUST keep their own projections. Method lookup MUST walk the
  same step: a call names a method on the target when the receiver type does not
  declare it, a method the receiver type declares wins over the target's, and
  an index expression reads through the step as well. Deref coercion at a call
  site is NOT modelled, and dereferencing a type with no `Deref` still returns
  the value where Rust would refuse it; both decisions are recorded in
  `docs/skipped-items.md` rather than left implicit. See 10.268.
- **8.23.24** A suspended frame MUST have something to wait for and a way to
  run beside itself: `sleep_ms(ms)` MUST be a future that suspends rather than a
  thread stall, `spawn(future)` MUST hand back a handle that can be awaited and
  MUST refuse to run when no loop exists, and `select! { name = future =>
  handler, ... }` MUST run the handler of the first arm that settles and cancel
  the rest. An `async fn -> Result<T, E>` MUST transfer its `Result` out of the
  awaitable, so `?` works on an awaited call. `timeout(ms, future)` MUST bound
  a wait: it answers `Result<T, String>`, `Ok(value)` when the future settles
  inside the budget and `Err("timed out after N ms")` otherwise, cancels the
  losing future, and refuses a settled value by name. These MUST hold on the
  python lane; the native lane maps `sleep_ms` to its own reactor timer, so an
  exported async fn can await one, but it does NOT expose `block_on`, `spawn`
  or `select!` yet, and the skip table says so rather than claiming parity
  (See 10.267).
- **8.23.23** An `async fn` MUST produce a frame that can suspend, and `await`
  MUST be spelled where Rust spells it: `expr.await` is a postfix operator and
  MUST parse, binding to the value on its left (`work().await`, not only
  `await work()`). `await` MUST be legal inside an `async fn` and MUST be
  refused anywhere else with one sentence naming both the missing `async fn`
  and `block_on`. Using the future itself where a value is expected — arithmetic
  on it, printing it, calling a method on it, assigning it to a typed binding —
  MUST be reported as `E003` with an `await` hint, never shown as
  `<coroutine object ...>`, and the abandoned coroutine MUST be closed so no
  `RuntimeWarning: ... was never awaited` follows the diagnostic. A call to `async fn` MUST hand back a future rather than a
  value. A future MUST be drivable from synchronous code (`block_on(future)`),
  two futures MUST be able to interleave (`join!(a, b)`), and a suspension point
  MUST exist that lets the other frame run (`yield_now().await`), because a
  driver whose frames never yield is a synchronous call with extra steps. See
  10.266.
- **8.23.22** Three surfaces that checked and then failed MUST hold: `count()` and
  `flat_map(f)` on an iterator MUST be iterator operations (the element count and
  the one-level flatten), never a call forwarded to the receiver's host object;
  `BTreeSet` MUST behave as the ordered set it names, inserting, testing,
  removing and counting like `HashSet` on every backend that implements it; and
  a slice pattern MUST bind its tail, so `[first, ..rest]` gives both the head and
  the remaining elements. See 10.265.
- **8.23.21** The five semantic rules Tier 2 settles MUST hold before lowering, on
  every backend, from the shared passes: (a) a borrow owns its place until the
  last use of its holder, so a second `&mut`, a use of a place under a live
  `&mut`, a returned `&local` and a return whose lifetime is not the promised one
  are `E009`; (b) an `impl` MUST provide exactly the associated types its trait
  declares and a call MUST satisfy the bounds written on the callee, `E001`
  otherwise; (c) `Rc`, `Arc` and `Cell` MUST run on the implemented backends, and
  a value that is not `Send` (`Rc`, `Cell`, `RefCell`) MUST NOT be captured by
  `thread::spawn` (`E001`); (d) a scope's own bindings MUST drop at its exit in
  reverse declaration order, and before `break`, `continue` and `return`, while
  `mem::forget` MUST suppress that drop and count as a move; (e) `for x in &v`
  MUST hold its borrow for the whole body, so a `&mut self` method called inside
  it is `E009`/`E0502`. See 10.264.
- **8.23.20** `Pin<T>` MUST be the pin surface, and it MUST mean what `Pin<Box<T>>` means: `Pin::new(value)` moves the value in and returns `Pin<T>`, while the wrapper itself is an ordinary owned value that MAY be moved (`let q = p`), passed by value and returned. `*p` MUST be a place, not a value: reading a `Copy` type through it is allowed, and a by-value use of any other type MUST be refused with `E009` ("cannot move out of pinned value"), because moving it out would undo the promise instead of testing it. `&mut *p` MUST be refused with its own `E009` sentence, since the surface has no mutable access path, and reads through `&*p` and method calls MUST behave like the wrapped type. The python and native backends MUST implement this surface; the c99, zig and wasm backends MUST refuse the type by name, zig naming the boundary rather than failing inside its own build. See 10.263.
- **10.255** A union is one storage with several views: the Python runtime packs the written field into the front of a `bytearray` and unpacks the read field from the same bytes, which is the only representation that keeps `write a; read b` equal to what C does. C99 keeps its plain `typedef union`, Zig reuses `extern union` so the layout question is answered by the C ABI rather than by Zig's field ordering, and Rust uses `#[repr(C)] pub union` with `unsafe` field access, since reading a union field is precisely the operation Rust will not check. Union fields are restricted to scalars because a `String` or `Vec` field would make the overlap an ownership question with no shared answer. Passing a union by value inside a program is allowed everywhere; passing one to Python is not, because `ctypes` has no type for it and pyo3 cannot convert it, and a backend MUST say so rather than emit a function that fails at call time. See 8.23.14.
- **10.256** `#[no_mangle]` is not a comment: it is the promise that the symbol name survives code generation, and the test for it is another translation unit linking against the artifact. C99 emits the name without its `pg_` prefix, Zig uses `export`, and Rust uses `#[no_mangle] pub extern "C"`; all three keep the Python entry point they had before, so making a symbol visible never removes it from the module. `extern "C" fn f(...);` is the import half: the program carries a signature but no definition, the native backends emit a declaration and let the loader resolve it (the tests resolve `llabs` from libc, which is a real symbol rather than a stub), and Rust additionally wraps the call in `unsafe` because no compiler can see the callee's contract. Python substitutes a stub that raises, so `check` still validates the call — including its arity — without pretending the call can run. Deduplication is by name and signature: two modules that declare the same C function emit one declaration, and two functions that claim one symbol are a translation error. See 8.23.15.
- **10.257** A `Condvar` pairs with a `Mutex`, and its notification is *sticky*: `notify_one`/`notify_all` increment a counter that the next `wait` consumes, so a notification that arrives before any thread waits is not lost and a `wait` with a pending notification returns without parking. That is deliberately not the platform contract, where a notify with no waiter disappears; the sticky model is what lets the python and native backends agree without modelling a scheduler, and it is the only model in which the language's single-threaded tests can assert wake-up behaviour deterministically. `wait` returns the guard it was given, re-acquired, so the caller keeps exclusive access across the wait; the mutex is released while the thread is parked, which is what makes the pairing useful. `Condvar` needs a thread model, so the c99, zig and wasm backends refuse it by name rather than letting a compiler they never run report an undefined symbol. See 8.23.16.
- **10.258** An `[T; N]` binding MUST reach the native backend as a Rust array, not a `Vec`: the annotation carries the length, so `let a: [i64; 4] = [1, 2, 3, 4];` emits an array literal and `[x; n]` emits the repeat form, because `vec![...]` is a growable value and does not unify with `[T; N]`. An index that is not `usize` MUST be converted rather than passed through, since Rust defines indexing on `usize` alone and `a[i]` with `i: i64` would otherwise fail to compile on the one backend that keeps the fixed length. The `Vec` path is unchanged: an unannotated `vec![...]` binding still lowers to `Vec`. The python backend keeps lowering the same source to a list, so the printed values agree on both backends. See 10.140.
- **10.259** A lane value keeps its width in its type, so `Vector<f64, 4>` lowers to a four-element array on the native backend (`[f64; 4]`, with a mask as `[bool; 4]`) and to a fixed-length lane object on the python backend whose `__getitem__`/`__setitem__` the existing index lowering already reaches. Every operation is a generic helper over the width, so one definition serves any `N`; a `f32` lane rounds through `struct` pack/unpack because the interpreter's float is `f64` and a lane of `f32` must behave like the host's `f32`. A missing annotation is reported at the `splat` that needed it, naming the shape to write. The borrow and move checkers treat a lane as copyable exactly when its element is, which is what keeps `let b = a; a[0]` from being reported as a use after move on the native backend. See 8.23.17.
- **10.260** The `asm!` contract is parsed once, in `compiler/core/asm_spec.py`, and each backend only spells the result: the parser checks the four parts, that every output is a bound name, that a placeholder index stays inside the operand list, that braces are closed, that a clobber is `cc` or `memory` and not repeated, and that the operand count is at most eight. Each backend then renders its own dialect from the same `AsmForm`; the failure of one backend is that backend's error type carrying the shared message, so the same mistake reads the same way on all five. gcc numbers operands with `%k` and keeps clobbers in a third colon section; zig names them `%[ok]`/`%[ik]` and spells clobbers as a struct of flags; rust keeps `{k}` and needs `options(att_syntax)`. A template that the python or wasm backend is asked to run is refused at the call, naming the register file those backends do not have. The three host-compiler backends ask `require_assembler` before rendering, so a host whose assembler reads a different dialect refuses the call with the same sentence and the host's own name (`arm64`): the alternative is emitting text the assembler rejects, which reaches the user as a toolchain failure with no line and no cause. The dialect rule is therefore one of the few places where the same program compiles on one host and is refused on another, and the refusal says so. See 8.23.18.
- **10.261** A derived `Hash` is the hash of the fields in declaration order: Rust emits `#[derive(Hash)]` and Python passes `unsafe_hash=True` to `@dataclass`, because a dataclass is otherwise unhashable and a `HashMap` key would fail at run time on the interpreter while compiling on Rust. A derived `Ord` is the lexicographic order of the same tuple: Rust emits `#[derive(PartialOrd, Ord)]`, and Python defines `__lt__`/`__le__`/`__gt__`/`__ge__` over the field tuple, returning `NotImplemented` for a foreign type so the interpreter's own dispatch still applies. A written implementation removes the name from the derive list before emission, which is the only way Rust accepts both; Python additionally prefers the written `clone` in `_runtime_clone` and the written `fmt` in `_runtime_debug`, because the reference implementation reached those helpers regardless of a class method. A `f64` field in either derive is refused with the field's name and type, so the same program fails on every backend instead of failing inside `cargo` alone. See 8.23.19.
- **10.262** A shared library built by the c99 backend MUST carry a host-relative identity, because the file is built under a temporary name and renamed into the cache: on Darwin the linker stamps the output path into the library as its `install_name`, and a stamp naming a temporary file makes a second translation unit link and then abort in the loader. The build therefore writes `-Wl,-install_name,@rpath/lib<polyglot_c99>.so` on Darwin, so the identity is the library's own name and the directory comes from `-rpath`, which is what ELF already does by recording no soname at all. A copy of the artifact MUST keep that name for the same reason. Reading the symbol table is host-spelled as well: GNU binutils wants `nm -D --defined-only`, Apple's `nm` has no `-D` and wants `-gU`, and Mach-O prefixes every C symbol with an underscore, so a test that asks one way only passes on one host and reports an empty table on the other.
- **10.263** `Pin<T>` is one rule in the shared move checker, not a trait: `_deref` reads the wrapped type out of the annotation, returns it when the use is a read of a `Copy` type, and reports the by-value move of anything else as `E009` with `kind="pinned"`; a `&mut *p` reports `kind="pinned-mut"` before any backend sees the program, because the surface promises one access path and refusing it later would mean one backend emitting invalid code and the other succeeding. The wrapper is real on both implemented backends and does nothing at run time beyond carrying the value: the native backend lowers `Pin<T>` to `PolyglotPin<T>` (a boxed value with `Deref` and no `DerefMut`), so Rust's own E0507 backs the check up, and the python backend lowers it to `_Pin`, which proxies reads (`len`, indexing, iteration, membership, `str`, equality, attribute reads) exactly because Rust reaches those through `Deref`. The value is that the promise is a static obligation rather than a comment: the checker rejects the same program on both backends with the same five lines, and a program that reaches either backend has already had the place rule applied. `Pin` does not cross the exported function boundary for the same reason `Mutex<T>` and `Rc<T>` do not: the pyo3 wrapper has no extractor for a Rust handle type, so a `Pin<T>` parameter is refused there by `E004` on the native backend today, unchanged by this clause. See 8.23.20.
- **10.265** The three fixes are one class of bug: a name that reached the host
  object instead of the language. `count` and `flat_map` were absent from
  `_METHOD_HANDLER_NAMES`, the registry that decides which handler sees a method,
  so translation fell through to the generic attribute call and Python ran
  `list_iterator.count()`; both are now registered with `_handle_vec_iterator_methods`
  and lower to `_runtime_vec_count` (a `len` of the materialised sequence) and
  `_runtime_vec_flat_map` (map then extend). `BTreeSet::new()` lowered to a bare
  `new()` although `HashSet::new()` was `set()`: `BTreeSet` now lowers to the same
  `set()`, its annotation is normalised to `HashSet` in `_binding_type_with_nested`
  so every set method reaches the existing lowering, and an unannotated
  `BTreeSet::new()` infers the same type. Ordering is not modelled on the python
  lane — a `set` has no order — which is why the type is deliberately collapsed
  rather than given a private runtime class. The parser returned a bare `PatRest`
  for every `..` and never read the name after it, so `..rest` was a parse error
  while the backends already accepted `PatBinding(inner=PatRest)`; the name is
  now consumed and bound to the tail slice. Tuple rest with a name stays refused,
  as it was. See 8.23.22.
- **10.266** The async frame is three pieces on the python lane. The parser's
  postfix `.` branch now accepts `AWAIT` as well as `NUMBER`/`IDENT` and wraps
  the left operand, which is why `work().await` compiles and the prefix form
  keeps working. The translator tracks `_async_fn_depth`: `translate_fn`
  increments it for an `async fn` body and restores it in its existing
  `finally`, and the `Await` branch turns `await` into `ast.Await` above zero and
  keeps one refusal below it — the old message fired on every `await`, including
  legal ones, so the depth is what makes the message mean something. The driver
  is `_runtime_block_on`, a private `asyncio` loop that runs one coroutine and
  closes the loop; a value that is not a coroutine passes through unchanged, so a
  `block_on` around a settled value is not an error. `join!` lowers to
  `_runtime_join`, which gathers on one loop and returns the results as a list,
  and `yield_now()` lowers to `_runtime_yield_now` (`await asyncio.sleep(0)`),
  which is the only reason two frames can be seen to take turns. Both drivers
  refuse to run when an event loop is already running, because nesting two loops
  in one thread is not something the runtime can honour. What this is not: there
  is still no task spawn, no cancellation, no `select!`, and no timer, so the
  concurrency is two frames on one thread, not a scheduler. The c99 and zig
  backends still refuse `.await` by name (E007) and the native backend already
  emits `.await`. See 8.23.23.
- **10.267** The drivers are four runtime helpers plus one macro reader.
  `_runtime_sleep_ms(ms)` is an `async def` over `asyncio.sleep`, clamped at
  zero, so awaiting it yields the loop; `_runtime_spawn(future)` is deliberately
  a plain function, because an `async def` would return a coroutine whose value
  is the task and `h.await` would then hand back the handle instead of the
  value — the first version did exactly that and the test read a task where it
  expected an int. It closes the future on the no-loop path so a refused
  `spawn` does not leave an unawaited coroutine behind. `select!` arrives as an
  opaque brace token stream, so `_parse_macro_fragment` re-parses each arm in
  the shape it would have had inside a `let` and returns the already-lowered
  expression; `_split_top_level` splits on commas and `=>` without descending
  into brackets, so a call inside an arm is one piece. The arm's handler becomes
  a one-argument lambda, which is what gives the winning value its name, and the
  whole macro lowers to `await _select([...])` because Rust's `select!` awaits
  internally and the source has no `.await`. `_runtime_select` waits with
  `FIRST_COMPLETED`, takes the settled task in list order, cancels the others and
  calls the handler. Handlers must be expressions: a statement block inside an
  arm is refused by name. See 8.23.24.
- **10.268** `_runtime_deref` already owned the wrappers it had built — `_Strong`
  unwraps the `Rc`, the `Cell` and `Mutex` guards read through `get`, `_Pin` and
  `_ManuallyDrop` unwrap themselves — and returned everything else unchanged,
  which is the right answer for a reference on a lane where references are the
  identity. A user type was in that "everything else", so `*w` on a
  `impl Deref` wrapper handed back the wrapper. The helper now looks for a
  `deref` method on the value's class and calls it, after the owned wrappers and
  before the identity fallback; the projection is therefore the type's own
  `impl` rather than a second copy of the trait in the backend. See 8.23.25.
- **10.269** The runner is in-process, so it cannot stop itself; that is why a
  loop was skipped. `api/proptest_runner.py` gives it a process: `plan()` in
  `api/proptest.py` builds the case list without running it, each child takes
  `cases[index::count]` of that same list (so the split does not depend on how
  many functions were skipped), and the parent starts every child in its own
  session so a deadline kills the whole group. A missed deadline is a timeout
  outcome, not a crash. The parent compiles the program once before dispatching,
  because a child that dies on E001 would reduce the five lines to an exit code.
  Findings are shipped as JSON with an `order` list — each outcome's position in
  the whole plan — so the merge prints exactly what a serial run prints instead
  of grouping by shard. Args and values travel through a `__repr__` escape, so a
  boundary value the JSON encoder cannot express still renders as itself. See
  8.23.26.
- **10.271** The float predicates are three helpers in the python lane —
  `_f64_is_nan` is `value != value`, `_f64_is_infinite` compares against the two
  infinities, `_f64_is_finite` is the negation of both — and one branch in
  `_handle_tail_methods` that turns the three names into those calls. The
  constants are folded in the `Path` branch of `translate_expr` from
  `sys.float_info` and `float("inf")`, so `f64::MAX` is a literal in the
  generated source. The native lane needs none of this: `is_nan`, `is_infinite`
  and `is_finite` are real `f64` methods, and the emitted source keeps the
  names. See 8.23.28.
- **10.272** `_LinkedList`, `_FrozenSet` and `_BitSet` are runtime classes next
  to `_VecDeque`, and `LinkedList::new()`/`BitSet::new()`/`FrozenSet::new()`/
  `FrozenSet::from_vec(..)` are path branches beside the existing `VecDeque`
  ones, so the generic method path finds the methods by name. `set.freeze()` is
  one tail-method branch; because `union` is also a keyword, the parser now
  accepts a word-shaped keyword as a member name after `.`, which is what makes
  `set.union(other)` parse. `remove` is one shared helper `_seq_remove`: a list
  removes by index (`Vec::remove`), everything set-like removes by value, and
  the value decides instead of an annotation. `_FrozenSet` keeps a `frozenset`,
  so it is hashable and `__eq__` compares contents; `_BitSet` keeps the indices,
  so iteration is ascending for free. On the native lane `LinkedList` is a real
  `std::collections::LinkedList`, while `FrozenSet`, `BitSet` and `freeze()` are
  refused with `E007` by name. See 8.23.29.
- **10.273** `..<` is not a new token: the lexer still produces `DOTDOT` and
  `LT`, and the range branch of `parse_expr` consumes the `LT` only when it is
  adjacent (same line, position `dot.pos + 2`), so `a..<b` is a range and `a..`
  followed later by a comparison is not. The usage detail that surfaced with it
  was `count()`: `_handle_tail_methods` maps every argument-less `count()` to
  `_rust_len`, because python's own `range.count` takes an argument and the
  language's never does. See 8.23.30.
- **10.274** A format string is lexed as one `FSTRING` token: `lex_string` keeps
  the braces when `formatted=True`, keeps `{{`/`}}` doubled for the parser to
  collapse, and copies a string nested in a hole verbatim so `f"a {"b" + c}"`
  is one token. `_parse_format_string` splits the value into literal and hole
  pieces, runs each hole through `Parser(lex_source(hole))` and requires it to
  consume its input, then builds a left-nested `Binary("+")` of literals and
  `_fmt(hole)` calls. That keeps the AST ordinary: the python lane already
  concatenates strings, and the native lane maps `_fmt` to `format!("{}", ..)`
  and treats it as a string operand, which is what keeps a four-piece
  concatenation from falling back to a raw `+`. See 8.23.31.
- **10.275** The integer-literal call is one condition in `lex_number`: a
  fractional part is read only when `.` is followed by something that is not
  another `.` and not an identifier start. `1.` still reads as a float because
  nothing follows it, `1..5` stays a range, and `42.to_string()` reaches the
  parser as `NUMBER DOT IDENT` instead of as a float literal with a trailing
  name, which used to be `E003 expected RPAREN, got IDENT 'to_string'`. See
  8.23.32.
- **10.276** An exception declaration is a `ExceptionDecl` item that joins the
  struct registries (`struct_names`, `struct_fields`, `struct_field_types`,
  `struct_field_type_nodes`), so a struct literal and `e.field` need no second
  rule; `translate_exception` emits a `@dataclass` subclass of `Exception` with
  a `__str__` over the first field and a `cause()` over `__cause__`/`__context__`.
  `Raise` lowers to `_raise(value, line=.., col=..)`, which stamps the position
  and the `E002` code onto the value before raising it; `CatchBlock` lowers to
  `ast.Try` with one `ExceptHandler`, and a `handle` naming anything that is not
  a declared exception is `E003` at the clause. `panic` gained the same
  `line`/`col` keywords, which is why an uncaught failure stopped reporting
  `at: <unknown>`. The native lane refuses the declaration, `raise` and `catch`
  with `E007`; zig refuses them with `ZigUnsupportedError`; wasm names `Raise`;
  c99 names the item. See 8.23.33.
- **10.277** `transpose()` is a method on both `_Option` and `_Result`, and each
  validates the inner type before moving it: `_Option.transpose` reads a
  `_Result` and returns `Ok(None)`, `Ok(Some(x))` or the error, while
  `_Result.transpose` reads an `_Option` and returns `None`, `Some(Ok(x))` or
  `Some(Err(e))`. The refusal for the wrong nesting names the expected shape
  instead of letting an attribute read fail later. See 8.23.34.
- **10.278** A mutable `static` lowered to `__static_NAME = _StaticBox(value)`,
  and `_static_slots` records the mapping so the `Ident` load and store paths
  read and write `__static_NAME.value`; that is why a nested function needs no
  `global` declaration. The folder had been treating every `static`, mutable
  ones included, as a compile-time constant, so `bump()` lowered `COUNTER + 1`
  to `1` and two of three bumps were lost on the CLI path while the same source
  through the API counted correctly. `program_constants` now skips any item
  whose `is_static` is set. Native lowers `static mut` to a
  `std::sync::Mutex<T>` plus a `__poly_static_read` copy helper, and c99 emits
  a file-scope `static` object and allows assignment to it; zig still raises
  `ZigUnsupportedError`. See 8.23.35.
- **10.279** `move` stays an ordinary identifier everywhere else: the parser
  looks one token ahead and only treats it as a closure introducer when the next
  token opens the parameter list. `Closure.is_move` carries the flag; the python
  translator snapshots the free names the body reads into `__capN` default
  arguments (`lambda __cap0, __cap0=n: __cap0`), which is a value captured at
  creation rather than a cell read at call time, and the rust emitter prefixes
  the same closure with `move`. Free names are the loads not bound by the body,
  its parameters or the host builtins; a nested closure keeps its own captures.
  See 8.23.36.
- **10.280** `_BinaryHeap` stores negated values in `heapq`, which is a min-heap,
  so `push` and `pop` negate back and the visible order is greatest first.
  `__len__` exists because `.len()` lowers to the host `len()` builtin rather
  than to the method, so a container that only had `len()` raised `TypeError`.
  `BinaryHeap::new` is dispatched to `_BinaryHeap()` by path, the same way
  `LinkedList::new` and `BitSet::new` are. `btreemap_keys` and
  `btreemap_values` return the mapping sorted by key, which is what makes the
  ordered map observable. See 8.23.37.
- **10.281** `_OnceLock` holds a sentinel plus the initialiser; `get_or_init`
  fills it only while the sentinel is present, so later initialisers are not
  called, and `get` returns `_Option` from the stored value. `OnceLock::new` is
  dispatched by path like the containers. The native lane already emits the real
  `std::sync::OnceLock`, so the same source compiles there without a new
  lowering; zig refuses the declaration by name instead of reaching a build
  error. See 8.23.38.
- **10.282** The library surface MUST answer with the value, not with the host
  object. On a `String` receiver, `slice(start[, end])` MUST fold a negative
  index from the end and clamp both bounds (an inverted pair is the empty
  string), `index_of`/`last_index_of` MUST answer `-1` for a miss rather than
  raise, `includes` MUST answer a `bool`, `concat` MUST concatenate,
  `replace_all` MUST replace every occurrence, `char_at` MUST answer an empty
  string past either end, `pad_start`/`pad_end` MUST pad to a width, and
  `to_lower`/`to_upper` MUST change case. On a sequence receiver, `at` MUST
  accept a negative index and answer `None` out of range, `slice` MUST clamp,
  `to_reversed`/`to_sorted`/`with_index` MUST return a copy and leave the
  receiver untouched, `join` MUST stringify every element with the separator,
  `includes`/`index_of`/`last_index_of` MUST mirror the text forms,
  `every`/`find_last`/`find_last_index`/`reduce_right` MUST take the same
  closures as their eager counterparts. `slice`, `index_of`,
  `last_index_of`, `includes`, `at`, `concat`, `char_at`, `pad_start`,
  `pad_end`, `to_lower`, `to_upper` and `replace_all` MUST be resolved by the
  value when the receiver carries no declared type, so an unannotated binding
  gets the text reading for a `String` and the element reading for a sequence.
  A scalar MUST expose `abs`, `sign`, `clamp`, `pow`, `hypot`, `min`, `max`,
  `floor`, `ceil`, `round`, `trunc`, `sqrt`, `cbrt`, `log`, `log2`, `log10`,
  `exp`, the trigonometric and hyperbolic pairs, and the formatters
  `to_string_base`, `to_fixed`, `to_exponential`, `to_precision`; `f64::PI`,
  `E`, `TAU`, `SQRT2`, `SQRT1_2`, `LN2`, `LN10`, `LOG2E` and `LOG10E` MUST
  fold to literals like the existing special values. `min`/`max` on a `Vec`
  receiver MUST keep the reduction reading, so the two receivers cannot
  silently converge.
- **10.270** The six Batch A surfaces are one change in the translator plus one
  refusal in every other lane. `TryBlock` is a new node lowered to
  `_result_block(lambda: ..)`: the lambda is the frame boundary that makes `?`
  raise the sentinel inside the block instead of returning from the function,
  and the helper returns the body's value unchanged when it already is a
  `_Result` — the first version wrapped it and `match` on the block bound the
  inner `Result`, which is how `print(Ok(5))` appeared where `5` was meant.
  `const fn` is `FnDecl.is_const`, and `_fold_const_call` needs the argument
  list to be literal after translation before it runs the body through
  `_eval_const_node`, so `square(4)` is `16` in the generated source while
  `square(v)` stays a call; depth is capped at 32 and nested const calls fold
  inside out. The tuple rest fix mirrors the slice branch: `fixed_count` minus
  the rest, a `GtE` length test, a slice for the rest slot, and a negative index
  for anything after it — `(a, ..mid, d)` bound `3` for `d` before that line
  because the trailing index was still the pattern index. `_VecDeque` is a list
  with `push_back`/`push_front`/`pop_*`/`front`/`back`/`get`, since a Python
  list already has both ends cheap. `TraitBoundError` is the new E001: the
  derive list is collected in pass 1, so `<` on a struct that never promised
  `Ord` and a `HashMap<K, V>` whose `K` never promised `Hash` are refused at the
  expression instead of reaching `'<' not supported` and `unhashable type`.
  `rust/codegen.py` emits `const fn` and `VecDeque` as themselves and refuses
  `try` with `E007`; `zig` gained `ZigUnsupportedError` because its emitter
  falls back to `0` for an unknown expression, which compiled a `try` block into
  a `const` of zero; `wasm` refuses `try` and `VecDeque` by name. See 8.23.27.
- **10.264** Tier 2 lives in two shared passes so both lanes report one sentence.
  `backends/borrow_checker.py` keeps the region rules: a `&mut` is recorded per
  place with a `last_use`, `new_borrow=True` at the creation site keeps a borrow
  from reporting itself, and `check_returned_references` reads the `let`-bound
  names of a body so a returned `&local` is caught where the frame would die.
  `for` opens a synthetic holder `__for_borrow_<line>` whose `last_use` is the
  last line of the body, and the mutating-method list (`push`, `clear`, `sort`,
  ...) is explicit: a method outside it is read as a read, which is the
  conservative direction the pass takes everywhere else. `mem::forget` is a
  `consume(name, "move")`, not a drop, so a later use is a use-after-move rather
  than a double drop. `backends/trait_conformance.py` runs from `check_moves`
  after arity and before the borrow pass, so an impl's associated types, an
  unused or duplicated HRTB binder, a call bound it cannot satisfy and a
  closure handed to `for<'a> Fn(&'a T) -> R` all fail before lowering, and
  `_check_thread_send` reads initialiser types (`let a = Rc::new(5)`) to see the
  capture a closure would make. The Python runtime carries the memory model:
  `_Strong.strong_count` exists because the attribute fell through to the owned
  value, `_Cell` provides `get`/`set`/`replace`/`take`, and `_scope_drop` wraps
  `_runtime_drop`, which is idempotent through `_polyglot_dropped`, so a value
  dropped at a block tail, again by `__del__` at frame exit, or moved out first
  is released once. See 8.23.21.
- **10.248** A mutable borrow of a field path (`&mut s.a`, `&mut s.a.b`) MUST be tracked by the path, not by the root binding. Two sibling paths (`s.a` and `s.b`) MAY be borrowed mutably at the same time, while an equal path, or an ancestor and its descendant (`s` with `s.a`), MUST conflict with `E009`. The existing last-use rule still ends a borrow at its last use, so an unused borrow does not block a later sibling. Index expressions are not fields and remain unsupported in a place path (`E003` in the foundation helper, `E008` at the source boundary).
- **10.205** `static_assert!(condition)` MUST be checked while compiling: the condition is folded over literals (`!`, `&&`, `||`, `+`, `-`, `*`, `/` and the six comparisons through parentheses), a false condition is a compile error whose text is the optional second string argument, and a true one emits no statement. A non-constant condition, a non-boolean result and a non-literal message are errors. Because the statement disappears, no backend sees the macro.
- **10.206** Integer `+`, `-` and `*` with two integer-literal operands MUST be evaluated while compiling. A result outside `i64` MUST be an error whose text names the operands and the value, because folding happens before code generation and cannot wrap; the same rule applies in every backend. Division is not folded, since `/` on integers produces a float. Arithmetic with a non-literal operand is left to the runtime.
- **10.207** `while let PATTERN = VALUE if GUARD { ... }` MUST bind the pattern names before evaluating GUARD, run the body only when GUARD is true, and end the loop when the pattern does not match or GUARD is false. A false guard stops the loop; it does not skip to the next value. The guard is type-checked, move-checked and borrowed like any other condition, and the Rust lowering spells the loop out because `while let ... if ...` is not stable Rust syntax.
- **10.208** A string literal MUST be able to span lines: the triple-quoted form `"""..."""` runs to the closing `"""`, keeps every newline in the value, and still honours backslash escapes; a raw literal (`r"..."` or `r#"..."#`) runs to its closing delimiter and keeps both newlines and backslashes verbatim. An unterminated literal of either form MUST be reported as an error naming the kind that was left open. The value is one string in every backend, so line breaks need no per-backend formatter.
- **10.209** `if let P1 = e1 && let P2 = e2 { A } else { B }` MUST test the bindings left to right: `e2` is evaluated only after `P1` matched, it may refer to the names `P1` bound, and a failed pattern anywhere runs `B` exactly once. Three or more `&& let` bindings chain the same way. The construct lowers to nested pattern tests, so every backend keeps its existing `if let` representation.
- **10.210** A declared array length MUST be honoured rather than decorative: a top-level `const N: i64 = 4;` resolves `[T; N]` to `[T; 4]` before checking, and a `let` whose annotation declares a length must have exactly that many elements when its initialiser is an array literal or the repeat form `[x; n]`. Any other count is a compile error naming the declared length and the actual count, with the same text in every backend. An initialiser whose length is not knowable while compiling (a call, a variable) is left to the runtime, because guessing is worse than silence.
- **10.211** Integer arithmetic MUST fold when both operands are integer constants, where a constant is a literal or a top-level `const` whose value is an integer literal (`const MAX: i64 = 4; MAX + 1` folds to `5`). Overflow outside `i64` is an error whose text names the operands, whether they were spelled as literals or as names. An expression with a non-constant operand, including a `const` whose value is not an integer literal, is left to the runtime.
- **10.212** The first argument of `println!`, `print!`, `eprintln!`, `eprint!` and `format!` MUST accept inline holes: `{name}` becomes a positional hole in the format string and the value of `name` becomes an extra argument, so `println!("n = {n}")` prints the value while the rest of the string is unchanged. `{{` and `}}` stay escapes, positional holes (`{}`, `{0}`) are untouched, and a brace that does not enclose an identifier is left as text rather than guessed at. The rewrite happens before code generation, so a backend only ever sees the format strings it already handled.
- **10.213** A precision specifier `{x:.N}` MUST mean N digits after the decimal point. Python's `str.format` reads a bare `.N` as N significant digits (`"{:.2}".format(3.14159)` is `3.1`), so the Python lowering adds the `f` type and yields the same digits as the Rust lowering (`3.14`). A specification that is not a precision is passed through verbatim.
- **10.214** A byte string literal `b"..."` MUST denote a vec of integers in 0..=255, one per byte of the literal encoded as UTF-8, and MUST be usable wherever an array literal is usable (`len()`, indexing, iteration). There is no `u8`, so the elements are `i64`; `b"A\\n"` is two elements (65, 10) and `b"é"` is two (195, 169). Escapes follow the string rules. An empty literal carries no element to infer from, so its vec type must be written (`let bs: Vec<i64> = b"";`). The literal lowers to an ordinary array before code generation.
- **10.215** `include_bytes!("path")` MUST read the file named relative to the file containing the call and fold to a byte vec of its exact contents, including NUL bytes, at compile time. A missing path is an error that names the target. The macro produces the same value as `b"..."` for the bytes 0..=255, so no backend needs a byte type to implement it.
- **10.216** `module_path!()` MUST fold, per file, to the module name of the file that contains the call: the file's stem, which is the name the namespacing pass uses for an imported module (`helper.poly` reports `helper`, the entry file reports its own stem). Expansion is per file, so a function defined in an included file reports that file, not its includer. A bare string (no file to resolve against) is an error.
- **10.217** The vec adapters `map`, `filter`, `enumerate`, `zip`, `chain`, `take_while`, `skip_while` and `collect` MUST keep the same element values on both lowerings and MUST compose when chained (`v.skip_while(p).take_while(q)`). They are eager: each call walks a finite vec and returns a new one, so no frame is suspended and no closure is stored in a heap object; `filter`, `take_while` and `skip_while` bind their closure parameter by value before the body runs, because the Rust iterator hands a reference. A call consumes its receiver, as a Rust `into_iter()` does, so the original vec cannot be used afterwards.
- **10.218** `Option::Some(value)` and `Option::None` written as paths MUST denote the same value as the bare `Some`/`None` spellings on both lowerings. They are an expression, not a call to a user function, so `Option::None` in return position and `Option::Some(x)` as a returned tail both produce an option value; neither may reach the backend as an undefined name. A `Some`/`None` written in a branch tail is produced after that branch's statements run, under the block-valued rule of 10.219.

- **10.286** A `String` parameter or return MUST cross a C ABI as a NUL-terminated
  byte pointer (`[*:0]const u8` on the zig lane, `const char *` on the c99 lane),
  so one ctypes call shape serves both. A returned `String` is a heap copy the
  caller owns; an index-returning text query answers `-1` for an absent needle
  and reports byte offsets, which match the python lane's code-point indices
  on ASCII input.

- **10.287** `HashMap<String, V>` and `HashSet<T>` MUST be lowerable on the c99
  lane with open addressing: `new`, `insert`, `get`, `contains_key`/`contains`,
  `remove`, `len`, `is_empty`. `insert` returns the previous value as
  `Option<V>` for a map and as `bool` for a set; `remove` frees the key copy
  immediately rather than leaving it in a tombstone. A receiver of an
  `Option`/`Result` method MUST be evaluated once, so
  `m.remove(k).unwrap_or(d)` removes one key, not two.

- **10.219** An `if` or `match` branch MAY contain statements before its tail expression; the branch value is the tail, and a branch with no tail is `()`. This replaces the earlier single-expression restriction, which raised `E003` before code generation and left the native lowering accepting a program the front end refused. A function whose last statement is such an `if` or `match` is parsed into the statement list rather than the block tail, so the lowering MUST treat it as the function's value when the function returns a non-unit type; the Python backend emits one branch body per arm, each ending in the branch value, instead of returning the arm's first statement. See 2.10.

- **10.220** A user type MAY implement the language `Iterator` trait, whose contract is `fn next(&mut self) -> Option<T>`, and `for x in it` MUST drain that type through `next()` on both mandatory backends. The Python backend MUST give such a type `__iter__`/`__next__` so the host loop calls `next()` and converts the `Option` into the loop value, raising `StopIteration` on `None`. The Rust backend MUST lower the loop to `let mut temp = it; while let Some(x) = temp.next() { .. }`, because the language trait is not Rust's `std::iter::Iterator` and no `Item` associated type is declared. Both lowerings consume the receiver, so a later use is `E009`. The Zig, C99 and WASM modes are outside this contract and may reject the loop.
- **10.221** `for x in v` over a `Vec<T>` is the `IntoIterator` form: it walks the elements in order and consumes the vec. The shared ownership pass applies `E009` to any later use of the binding, so `for` cannot silently read a vec that a later statement still needs; `values.clone()` or borrowing the vec is the documented escape.

- **10.222** `Option::filter` MUST accept a closure that receives the value by reference on the Rust lowering, as `filter`, `take_while` and `skip_while` already do for `Vec`: the Python lowering passes the value itself. A `match` arm bound by `Err(e)` MUST see the language `String` message, not the host exception: the Rust lowering converts the carried `PyErr` into its message at the binding, so `println!("{}", e)` prints `negative` on both backends rather than `RuntimeError: negative` on one.
- **10.223** `?` MUST carry the same carrier on both sides. A function returning `Result` may not use `?` on an `Option`, and a function returning `Option` may not use `?` on a `Result`; the mixed program is rejected before code generation with `E003`, one message naming both carriers, and the same position on every backend. The rule is checked in `compiler/analysis/question_marks.py`, so the Python lowering no longer reaches the runtime with an `AttributeError` on `_Option.__try__`. When the carriers match, `?` propagates the failure the carrier names: a `Result` operand re-raises its `Err` value and an `Option` operand answers `None` from the enclosing function. `Option ?` is therefore legal and MUST NOT fail at run time; the C99 and Zig lanes refuse it by name (`E002`), which is a capability gap of those lanes and not a rule of the language.

- **10.99** `#[terminates]` functions that call each other through a cycle MUST be accepted when every call in the cycle keeps each integer parameter non-increasing and strictly decreases at least one, because the sum of those parameters is then a ranking that drops on every call. A cycle whose only decrease is missing or spread across different arguments without a common measure MUST be rejected with `E002`, and the rejection MUST be identical on both backends. `check_program` verifies components in dependency order and passes the already verified set to each remaining function, so a call into a proven callee is accepted while a call into an unproven function is rejected. See 10.21.
- **10.100** An irrefutable `let` with a tuple or struct pattern MUST bind each name once, on both backends, instead of raising `E003`. A destructuring let without a value MUST remain `E003`, because there is nothing to destructure. See 6.4.
- **10.101** `while let Some(x) = it.next()` MUST drain a `Vec` iterator and stop on exhaustion, on both backends. The Python backend MUST model `.iter()` as the host iterator and `.next()` as a helper that converts `StopIteration` into `None`; an expression cannot catch it. See 10.33.
- **10.102** `Result::and_then` and `Result::or_else` MUST keep the error value across the chain, so a later `match` still sees the original message. This is a regression contract rather than a new feature: both runtimes already provide the combinators. See 10.36.
- **10.103** A constant pattern MUST compare against the declared constant on both backends, and the `box` pattern MUST match in Python. Native `box` patterns are a documented exemption (see Platform-defined exemptions): the language has no owning `Box<T>` type, so the native backend reports `E007` rather than pretending to unwrap one.

- **10.104** `import name;` and `import name.poly;` MUST parse without quotation marks and MUST resolve in a fixed order: the importing file's directory, then `~/.polyglot/lib`, then the bundled `stdlib/`. A bare name MUST look for `name.poly` and `name/index.poly`; an explicit `.poly` MUST be looked up as that file. A dotted path such as `import lib.utils;` MUST be rejected with a parse error that says module scopes do not exist yet, rather than resolving a file literally named `lib.utils.poly`. When a later root holds the same module, the compiler MUST emit a warning naming both paths and MUST still use the local one, because a reader's first question is which copy is in effect. See 10.36.
- **10.105** A missing import MUST fail as `E006` and MUST suggest up to three near-miss module names gathered from the same roots. Imported items MUST be expanded in place, in item order, and MUST share the include cycle stack, so a cycle across `import` is rejected rather than looping. Visibility (`pub`) and per-module namespacing are NOT enforced yet: an imported module's items join the importing program as one flat program, and this limitation MUST stay documented until a module scope exists. See 10.104.

- **10.106** A name declared in an imported module MUST NOT be used from another module unless it is `pub`; the violation MUST be `E011` and MUST name the declaring file and the referrer. A private declaration MUST remain usable inside its own file, and a local binding with the same name MUST suppress the check rather than produce a false error. Because items still share one flat scope, this pass rejects misuse but cannot hide the name; namespacing remains the later step described in 10.105. The shipped stdlib

- **10.107** An `import` MUST establish a name space: declarations of an imported file MUST be mangled with its file stem (`file_stem__name`), and references to them MUST resolve to the mangled name, whether unqualified (when exactly one imported file exports that name) or qualified (`file_stem::name`). An unqualified use exported by two imported files MUST be `E012`, naming the aliases. A qualified use of a non-`pub` declaration MUST be `E011`. `include!` MUST stay textual and inherit the includer's name space, and the shipped stdlib MUST stay flat (10.106).

- **10.108** The expansion MUST keep a symbol table mapping each mangled identifier to the authored `file_stem::name`, expose it on the program and print it with `polyglot symbols <file> [--json]`. Diagnostic and verbose-traceback text MUST demangle mangled identifiers before printing, so authors never see `utils__parse` in output.

- **10.109** The shipped stdlib MUST use the same name space as any imported file: each stdlib file is its own origin, its declarations are mangled with its stem, and user code may use `stem::name`. `include!` remains textual and keeps the includer's origin, so a prelude-spliced copy stays in the includer's scope. Stdlib stems MUST stay unique so unqualified resolution is never ambiguous.

- **10.110** Struct fields MUST carry `pub` when another module constructs them with a `StructLiteral` or destructures them with a `PatStruct`; a violation MUST be `E011` naming `Struct.field`. Field access on a value (`value.field`) is out of scope until field-type inference exists, and construction inside the declaring module is unrestricted.
- **10.111** The LSP MUST resolve go-to-definition across `import`: when the document's own index cannot resolve a name, it MUST use the program symbol table, and a unique `file::name` (qualified or unqualified) MUST jump to the declaring file and the span of the declaration's name. An ambiguous name MUST return null rather than a guess.

- **10.112** A function or struct MAY be marked `#[lock(rank = N)]`; struct rank applies to the methods in its `impl` blocks that do not carry their own rank. Calling a function of a strictly higher rank from one of a lower rank MUST be reported as `E010`, and the message MUST show the witness chain from the outer function to the higher-rank callee. Ranks are static: unranked functions are unchecked and no runtime support is required. Same-rank and descending-rank calls are allowed.

- **10.113** In the C99 backend a `String` is a borrowed `const char *`, so `a + b` MUST be refused unless both operands are string literals, in which case the concatenation MUST be folded at compile time into one literal. An allocation-backed concatenation is out of scope until the backend owns its strings (M3l).

- **10.114** In the C99 backend a concatenation bound by `let` (both operands non-literal Strings) MUST allocate through `pg_string_concat` and the binding MUST own that buffer: it is declared `char *` and released by `__poly_drop_owned_String` at every scope exit, including `return`, `break` and `continue`. A concatenation outside a `let` binding MUST be refused by name until ownership transfer (parameters, returns, assignment) is specified; that boundary is the remaining part of M3l, and 0-leak verification needs the valgrind CI gate.

- **10.115** A function whose `String` return value is an allocating concatenation MUST return `char *` and transfer that buffer to its caller; a `let` bound to such a call MUST own it and release it at scope exit. Ownership still does not transfer through parameters, and a concatenation outside `let` or such a return MUST stay refused by name.

- **10.116** A parameter MAY be declared `own name: String`. The callee then takes ownership of that buffer and releases it at every exit; the caller passes an owned value by moving it (the caller must not release it again) and MUST NOT pass a borrowed String such as a literal. Parameters without `own` stay borrowed and transfer nothing.

- **10.117** In the C99 backend a `Vec<T>` local instantiates one `pg_vec_<element>` C struct per element type: `i64`, `bool`, `f64`, and `String`. A `Vec<String>` stores borrowed element pointers, so its buffer is released but the elements are not; `Vec` of aggregates and mixed element types stay refused by name; `Vec` across the FFI boundary is covered by 10.290.

- **10.118** In the C99 backend a `&Vec<T>` parameter is a borrowed `const pg_vec_<element> *`: the callee may read `len` and index elements, but `push`, element assignment and a temporary passed to the borrowed parameter are refused by name; a mutable `&mut Vec<T>` borrow is the subject of 10.119. A `-> Vec<T>` return transfers ownership to the caller: the returned buffer is moved out of the source frame, and the caller drops it when its scope exits. A by-value `Vec` parameter is accepted at the C ABI as one borrowed `pg_vec_<element>` header; the caller keeps the buffer and the generated callee MUST NOT free it, so the parameter is read-only by contract even though C has no `const` on the struct.
- **10.119** In the C99 backend a `&mut Vec<T>` parameter is a borrowed non-const `pg_vec_<element> *`: the callee may `push`, assign elements through `v[i] = x`, and read `len`, and the caller passes `&mut name` or forwards an existing `&mut` parameter. An immutable borrow passed to a `&mut` parameter, a mutable borrow passed to a `&` parameter, a temporary passed to either, and a by-value `Vec` argument to either are refused by name. A mutated sequence is never freed by the callee; the owning `let` at the caller still drops the buffer at scope exit, so no borrowing path transfers ownership. See 10.118.
- **10.288** `Gc<T>` names the experimental Region-GC model of `docs/spec-16-region-gc.md`, which is not part of this contract. The frontend checks its placement rules and reports `E018` when a Collectable value would hold a borrow, and every lane refuses to lower a program that names `Gc` rather than compiling it into a type nobody owns. A program that does not name `Gc<T>` is unaffected. See 3 and 8.16.

  predates `pub`, so stdlib declarations are exempt until they are annotated;
  the check applies between user modules, local project files and installed
  libraries.

### Platform-defined exemptions

Rule 6 asks for Python/native parity except where the item is platform-specific. The following have no Python equivalent by design and are exempt from parity tests and from per-item justification in later sections: item 13 (native async timer and file I/O primitives), item 16 (distributed actor migration), item 17 (shared-memory mmap arena), item 20 (Apple Silicon `MAP_JIT` trace compilation), and the `box` pattern of item 5 (the language has no owning `Box<T>` type, so there is nothing for the native pattern to unwrap). C99 tuple values and tuple destructuring lets are another exemption: that backend has no tuple type, so the pattern reports its documented unsupported-construct boundary. Their tests assert the documented limitation or model boundary instead of a cross-backend result.

- **10.65** Hover, `textDocument/definition`, and `textDocument/documentSymbol` MUST answer from one index pass over the parsed program, covering functions, `impl` methods, parameters, `let` bindings, struct fields, enum variants, constants, and type aliases with each name's own line and column. Definition MUST prefer the nearest declaration on an earlier line, so a shadowed `let` resolves to the binding its use sees, and MUST return `null` when the reference is ambiguous rather than a plausible wrong answer. Document symbols MUST nest fields and variants under the type and methods under the `impl`, not return a flat list. The index is not a scope resolver, and 10.65 MUST NOT be read as claiming name resolution across functions. See 10.40 and 10.60.
- **10.66** Semantic tokens MUST use LSP delta encoding: five integers per token, relative to the previous token, with the first token relative to line 0, character 0. The legend MUST list only types the implementation distinguishes, and every declared type MUST either be emitted or be documented in the README as not yet emitted. Comments MUST be found by a scan that skips string literals, because the lexer discards them, and a declaration identifier MUST carry the `declaration` modifier. See 10.65.
- **10.61** `polyglot repl` MUST wrap each entered line in a generated `fn __repl() -> i64 { ... }` body, translate it through the same front end, and execute it in one namespace built by `compile_rust` so the runtime helpers are present. It MUST print the value of a bare expression, rebase every reported position onto the user's line (including the `at: L:C` text inside the message), and refuse a line that names a host-interpreter escape (`eval`, `exec`, `open`, `__import__`, dunder attributes, and the closed list in `api/repl.py`) instead of executing it. It MUST NOT claim cross-line type inference or cross-line `E009` tracking: the unit of checking is one line. See 8.23.3 and 10.7.
- **10.62** `polyglot doctor` MUST report the interpreter and the optional toolchains (`cargo`, `rustc`, `zig`, `wasmtime`, `cc`, `valgrind`) with the version line each reports, MUST exit 0 when the Python lane works regardless of the other lanes, and MUST NOT attempt to install anything. A missing tool is a disabled backend, not a broken installation. See 10.23 and 10.20.
- **10.63** `polyglot bench` MUST time lex, parse, translation, and compile+run separately over a named sample, report the median of the requested rounds, and state in its own output that the numbers are informational. It MUST NOT gate on a wall-clock ratio, because such a gate measures the machine. See 10.12.
- **10.64** `polyglot run --watch` MUST poll the file's modification time and size with the standard library only, re-run after each change, keep running after a run that fails (printing the same diagnostic the one-shot run prints), and exit 0 on Ctrl-C. `polyglot new --tutorial` MUST keep `main.poly` runnable and confine the deliberate error to `exercises/cast.poly`, and the tutorial text MUST name the broken line so the walkthrough is reproducible. See 10.61 and 10.62.

## 11. Versioning

- **11.1** Any change to Section 8 MUST increase the specification version.
- **11.1.1** Entries 11.21–11.37 record work folded into the v0.4.0 release. Their earlier labels (`v0.3.9`, `v0.3.9+`, `v0.3.9++`, …) were staging markers written when each entry landed; with the v0.4.0 bump those batches were released, and the specification version in the title of that release was v0.4.0. A `+`-suffixed marker retained in an older entry's history MUST NOT be read as a version that shipped on its own.
- **11.2** Narrowing a platform difference MUST be recorded as a version increase and MUST NOT be introduced as a silent test change.
- **11.3** No async parity test may be added before the async execution model is moved out of Experimental.
  - **11.3.1** A parity test is a test that asserts identical observable behaviour across both backends for the same input. A test that asserts backend-specific behaviour, such as the synchronous Python async test required by 6, is not a parity test.
- **11.4** v0.2.3 narrowed 8.3.2 from `RustCompileError` to a dedicated pre-compiler rejection, and recorded the native Box pattern rejection test in `tests/test_native_n2a_patterns.py`.
- **11.5** v0.2.4 added 9.9 (minimum Python version), clarified 9.7.1 (failure signature), added 8.3.2.1 (Box pattern source location), added 6.1.1 (full async as planned core feature), added 10.19 (no silent removal of platform differences), and clarified 4.2.2 and 8.9.3 (translation-time warning).
- **11.6** v0.2.5 retired 2.4.5 and 10.9, added 2.4.14 for range loop variable types, moved 2.4.4 and 8.6.1–8.6.3 acceptance criteria to Pass, and recorded the completed N7 type-boundary rules.
- **11.7** v0.2.6 un-deferred the collections-layer `HashMap`, specified its supported API and type sets in 7.2.6–7.2.7, and documented the native `get_mut` copy limitation in 8.10.2 and 10.20.
- **11.8** v0.2.7 added dedicated tests for Platform-defined Result/Option combinators, un-deferred native `Result::and_then` and `Result::or_else`, and updated their acceptance status.
- **11.9** v0.2.8 added opt-in termination checking for `#[terminates]` functions, a conservative shared checker for bounded ranges, decreasing `while` variants and recursive descent, and matching pre-execution errors in both backends.
- **11.10** v0.3.0 records F1 delivery: package metadata, the `run`/`build`/`check` CLI, Quick Start and examples, and delivery acceptance criteria.
- **11.11** v0.3.1 records M6: the concrete `include!` one-way inclusion directive, recursive expansion, and cycle/missing-file diagnostics.
- **11.12** v0.3.2 records M7: stable diagnostic error codes, AST character spans, and the extended five/six-line diagnostic format.
- **11.13** v0.3.3 records M4-remaining: additional fixed-width integer types, integer boundary diagnostics across all integer types, and documented Python/native `as`-cast behavior for those types.
- **11.14** v0.3.4 records M3-remaining: HashMap API completion targets, BTreeMap/HashSet collection types, extended supported key/value sets, and documented partial implementation status.
- **11.15** v0.3.5 records completion of M3-remaining and M4-remaining, include-system hardening, M7 span/JSON diagnostics hardening, and the documentation, packaging, and CI tooling pass. It adds 8.1.5–8.1.7 for float, `char`, and `bool` cast differences and 10.28–10.31 for the corresponding limitations and the unreachable native E003 path.
- **11.16** v0.3.6 records the real native async event loop: a single-threaded `mio` reactor with task wakers, timers, Unix fd readiness, and an `asyncio` bridge. It updates 6.3, 6.4, 8.2, 10.2, and 10.8 for Send-aware cross-thread awaits and supported async `&self` methods, and adds 10.34 for the runtime-internal timer/I/O helpers. Async remains Experimental.
- **11.17** v0.3.7 records type-aware `Option::map` and `Result::map` support in both backends, retires 10.6, and adds the `map` row to 7.2.4. `Vec::map` retains collection semantics under the same receiver-type dispatch rule.
- **11.18** v0.3.8 records the bundled zero-dependency standard library: the `std:` include namespace, path containment and `E006` handling, `std:`-only deduplication, the eight shipped modules, and wheel packaging for `stdlib/*.poly`. It adds 9.2.1–9.2.3 and 10.35.
- **11.19** v0.3.8 also records the opt-in experimental pillar foundations: quiescent-point hot-patching, sandboxed compiler-pass evolution, bounded certificate-checked synthesis, deterministic cross-FFI checkpoint replay, and guarded speculative specialization. They are explicitly outside the stable conformance surface; 10.36 records their safety boundaries.
- **11.20** v0.4.0 records the unified capability registry for the ten pillars (100 functions), the dual-backend host bridge and generated PyO3 binding scaffold, and the `#[gpu]`/`#[npu]` span-aware `E007` feature gate. Parity is defined as identical names and diagnostics on both backends, not as universal availability of privileged mechanisms. See 10.37 and `docs/unified_pillars.md`.
- **11.21** v0.4.0 lowers `vec![...]` (including `vec![value; count]`) and `String::from(...)` in both backends, adds lazy `Option`/`Result::unwrap_or_else`, adds the pure-`.poly` `std:fs` module and its trusted host seam (8.11), broadens `if let` to expression positions and builtin `Ok`/`Err`/`None` patterns (5.4), adds `HashMap` `entry(k).or_default()`, extends `#[terminates]` proofs to multiple self-recursive calls with call-site `E002` spans, expands `stdlib/algo` and `stdlib/str_utils`, and adds structured fix hints plus LSP diagnostic publication. It retires 10.12, 10.32, and 10.33 and adds 10.38–10.41.
- **11.22** v0.4.0 documents the opt-in Zig execution mode: `get_backend("zig")` and `--backend zig` on `run`, `build`, `exec`, and `compile`; Zig-style saturating arithmetic (`+|`, `-|`, `*|`); arbitrary bit-width `uN`/`iN` integers; `#[parallel]` range-loop splitting; and `SimdN<T>` vector builtins with horizontal reductions. It adds 8.12 and 10.42 and records the mode's C-ABI truncation, narrow AST subset, cache, and lack of synchronization guarantees. The experimental mode is not part of the Python/native parity contract.
- **11.23** v0.4.0 adds 9.20 and 13.3.7 (the ordered `hard-frames-parity` release-gate stage with fixed seeds), 13.2.7 (shared WASM preflight diagnostics and compile-time aggregate specialization with explicit dynamic-ABI boundaries), and records that the four Zig SIMD/parallel C-ABI defects are fixed. The three-way parity matrix now runs all 12 cases on all three backends with zero skips.
- **11.24** v0.4.0 adds 9.21 and 13.3.8: research frames H–K (bounded formal methods, termination/variant proofs, hard-state migration/replay, and adversarial verification) with explicit `Unknown`/bound/timeout boundaries and no WASM or JIT changes. The release gate gains a `research-frames` stage with an injectable in-process spec-oracle runner, and the wheel package list includes `tools.adversarial*`.
- **11.25** v0.4.0 upgrades the Zig backend for Zig 0.17.1 and adds three pure-Python language/runtime models. The Zig changes add 8.12.11–8.12.14: signed `/` and `%` lower to `@divTrunc`/`@rem`, slice indexing is bounds-checked via `_zig_at`/`_zig_at_mut` (revised later: 8.12.12 and 2.9.1 record that `[*]T` carries no length and `ReleaseFast` disables Zig's own check, so indexing is unchecked and an out-of-range read is undefined behaviour), `Result<T, PillarError>` lowers to `PillarError!T`, and labeled-block `break <value>` uses an untyped label. The new models add 8.13 (`compiler/gleam_style/`: total ADTs with exhaustive-match witnesses, bit-array patterns with checked bounds, cross-target capability contracts), 8.14 (`compiler/mojo_bridge/`: value/origin lifetimes, contiguous layouts with SIMD lane analysis, an honest MLIR probe, PEP 667-safe CPython interop), and 8.15 (`runtime/actor_otp/`: share-nothing actors, OTP supervision with restart budgets, let-it-crash fault reports and bounded telemetry). They add 10.43–10.45 and are outside the Python/native parity contract.
- **11.26** v0.4.0 records shared ownership checking: `backends/move_check.py` runs before both backends and raises `E009` (8.16), `stdlib` was made Unicode-safe with `read_lines` and `Counter::top_key`, the CLI gained `polyglot new` and `polyglot explain`, and `examples/` gained three task-oriented programs plus a benchmark suite. It adds 8.16, 10.46, and moves the one native diagnostic that used `E009` for an out-of-range cast literal to `E008`, restoring the E001–E008 pillar surface.
- **11.27** v0.4.0 records the expansion frontier: `distributed/frontier.py` (8.17), `tools/dst/` (8.18), `compiler/macro_engine/` (8.19), `runtime/ipc/` (8.20), and `bootstrap/` (8.21). Each is a bounded model whose limit is recorded in 10.47–10.51, and each reuses the project's existing E001–E008 diagnostic surface rather than adding codes. They add five named test files to the fast suite and sit outside the Python/native parity contract.
- **11.28** v0.4.0 gives the Zig backend a Zig-exclusive surface: five integer intrinsics (8.12.15), `#[packed]` structs (8.12.16), `bitcast!` with `bitsizeof!`/`sizeof!` (8.12.17), and `#[unchecked]` functions (8.12.18), implemented in `zig/intrinsics.py` as the single authority table plus a Python mirror. The width model and the rounded `sizeof!` limit are recorded in 10.52, `tests/test_zig_special.py` adds 19 cases with a worked example in `examples/zig_intrinsics.poly`, and every rejection reuses `E001`/`E003` rather than adding a code.

- **11.29** v0.4.0 extends the Zig-exclusive surface with a second batch: overflow reports and wrapping arithmetic (8.12.19), rotations (8.12.20), float/integer conversions (8.12.21), `alignof!` (8.12.22), byte-buffer `@memcpy`/`@memset` intrinsics (8.12.23), and `Simd::reduce_and`/`or`/`xor` in 8.12.8. All of it lives in `zig/intrinsics.py`, keeps the width model of 10.52, adds the limit entry 10.53, and reuses `E001`/`E003`; `tests/test_zig_special.py` grows to 34 cases.

- **11.30** v0.4.0 makes runtime failures reportable: a guard that fails at run time now carries `E002`, the line and column of the failing expression, and a fix hint instead of leaking the host exception's name (2.9). The Python backend raises `RuntimeFailure` from `_div`/`_mod`, `_at`, `_panic`, and the assert helpers; the CLI prints `error[E002]: <message>` with `note: runtime failure` and `at: line N, column M`; the Zig backend prints the same two lines through `_zig_fail` and exits non-zero. Float division by zero now follows IEEE 754 instead of raising, which also fixes a Python/parity divergence. The behaviour that is out of scope is recorded in 10.54; `tests/test_runtime_failures.py` adds 16 cases and the fast baseline moves to 3390.
- **11.31** v0.4.0 builds on 11.30 with explicit release and borrow conflicts (8.16.6-8.16.11). `drop(x)` releases an owned value early and is rejected when it releases a moved value (`kind = "moved"`) or the same value twice (`kind = "double-drop"`); a read after release reports `kind = "drop"`; a move or assignment while a borrow is live reports `kind = "borrow"`, which now takes precedence over the plain use-after-move diagnostic. Borrow death is bounded by last use, loops are checked to a header fixpoint instead of a single pass, and the host-seam arity scan (`E003`) runs ahead of ownership so a malformed call is never reported as a move. All of it lives in `backends/move_check.py::check_moves`, the single entry point the Python backend, the native build, and the native code generator all call; the Python backend lowers `drop` to a no-op runtime hook. The known limits are recorded in 10.55, and `tests/test_ownership_drop.py` adds 21 cases, moving the fast baseline to 3411.
- **11.32** v0.4.0 adds the Rust ergonomics packages of 8.22: `backends/rust/traits_ext` (coherence planning with the orphan rule and an explicit exclusion-list escape from blanket overlap, blanket composition with cycle detection, disjoint fast-path dispatch with an honest `requires_specialization` flag, and iterator/`Try` associated-type shapes), `backends/rust/borrow_ergo` (field and window splitting, generational arena planning plus an executable epoch simulation, and reverse-order cleanup guards), and `backends/rust/async_interop` (error chains, non-short-circuiting aggregation, retry/deadline/cancel plans, and PyO3 result/enum conversions with a GIL-region check). All three are plan-level: they generate no Rust and invoke no Cargo, every input is validated against the `E001`-`E008` surface, and no performance or soundness property is claimed. The limits are recorded in 10.56, the three test modules add 87 cases, and the fast baseline moves to 3498.
- **11.33** v0.4.0 records the bounded expansion batches in 8.23: the public `E009` registration, `while let`, extended Vec/String/BTreeMap/HashSet/HashMap entry methods, the bounded syntax set (`let else`, struct update `rest`, type aliases, simple `use`, inline `mod`, labelled loop control), LSP recovered multi-diagnostics with UTF-16 positions, the Python-only located guard for index assignment, shared `E007` macro-pattern rejection, the shared unreachable-after-return warning, and native source attributes, validated `#[repr(transparent)]`, local helper allows, borrowed `&Vec`/`&String` lowering, and literal comparison folding. It retires 10.7, narrows 10.16, 10.23, 10.40, and 10.41, updates 2.9.1 and 10.54, adds 9.22–9.23 and 10.59, and adds the paired tests named in 8.23. The fast and slow baselines are updated in 12.1 from the measured final run.
- **11.34** v0.4.0 records the Python ≥3.10 host floor and the opt-in experimental C99 execution mode: `get_backend("c99")` and `--backend c99` on `run`, `build`, `exec`, and `compile`. The C99 subset covers top-level functions, `let`/assignment, `while`, scalar `i64`/`f64`/`bool`, `String` literals with `==`/`!=`/`len`, local `Vec<i64>` with `push`/index/`len`, local scalar-field structs, range `for`, and integer `match` over literal/wildcard arms; concatenation, aggregates crossing the FFI boundary, guards, and non-literal patterns are rejected by name. The artifact is a C translation unit compiled with `cc` and loaded over `ctypes`; the mode is outside the Python/native parity contract.
- **11.35** v0.4.0 merges the two `if`-expression variants into one rule (2.10): a branch is block-valued, may hold statements, and yields its tail or `()`. The front end no longer refuses statements in a branch. The Python lowering materialises a block-valued branch into a temporary and treats a trailing `if`/`match` statement as the function's value; the Rust lowering already emitted `{ stmt; tail }` and now writes `()` explicitly when a branch has no tail. `tests/test_block_valued_branches.py` pins the `if`, `match`, `next()`, unit-branch and parity cases. Fast baseline 3738 passed / 90 skipped, slow 659 passed / 4 skipped.
- **11.36** v0.4.0 gives the language an iterator protocol: a user type that implements `trait Iterator { fn next(&mut self) -> Option<i64>; }` now drives `for`, through `__iter__`/`__next__` on the Python backend and a `while let Some(..) = temp.next()` drain on the Rust backend (10.220). `for x in vec` is recorded as the consuming `IntoIterator` form whose later use is `E009` (10.221). The trait declaration is not emitted into Rust, so no `Item` type is needed. `tests/test_iterator_protocol.py` pins both lowerings, parity, and the consume error. Fast baseline 3742 passed / 90 skipped, slow 658 passed / 4 skipped.
- **10.224** `polyglot test --generate --filter NAME` restricts the generated cases to functions whose name contains `NAME`; excluded functions still appear in the `skipped` list with the reason `filtered out by --filter NAME`, so a narrowed run accounts for every function it declined to exercise. The exit code is unchanged, and a filter that matches nothing exits `0` with zero cases.

- **10.225** `#[verify]` on a function requires a complete bounded symbolic proof from Frame H at compile time. The function's parameters and return type must be scalar (`i8`-`i64`/`isize`/`u8`-`u64`/`usize`/`bool`, or `()`), it must stay inside Frame H's construct subset, and its bounded exploration must finish with every path decidable. Bounds may be declared as `#[verify(max_steps = N, max_unroll = N, max_paths = N)]`; an exhausted bound is `E002`, a construct or signature Frame H cannot model is `E003`, and the check runs in `compiler/analysis/verify_attributes.py` before either backend. A function without the attribute is unaffected.

- **10.226** `polyglot bench` takes `--rounds` (alias `--iterations`), `--warmup N`, `--profile`, and `--compare FILE`. `--warmup` runs N discarded repetitions of each sample before measurement and is echoed in both the human and JSON output, so a warm-up never hides inside a median. `--profile` prints the sample's cProfile hotspots over the program's own functions. `--compare` reads a file written by `bench --json` and prints per-sample baseline, current and ratio; an unreadable file is exit `2`. None of these flags introduces a pass/fail threshold or compares machines as a verdict.

- **10.227** The visualizer takes `--theme dark|light|auto`. The page keeps its dark palette by default; `light` appends a `:root` override, `auto` wraps the same override in `prefers-color-scheme: light`, and neither touches the page structure. The remaining bookkeeping surfaces are recorded here rather than left in the skip table: `telemetry --section hotpatch` renders its schema, status and warnings (`10.135`); `check` accepts `--all-errors` together with `--json`, `--quiet`, `--fix` and `--error-format` in any combination, and `--all-errors` reports every recovered diagnostic (`10.139`); the visualizer has taken `--host`, `--port`, `--no-open` and `--verbose` since `10.96`.

- **10.228** `docs --export DIR`, `docs --watch`, and `docs --serve --open`. `--export` writes one escaped HTML page per `docs/*.md` plus an `index.html` linking them, so the bundle opens from disk with no server and no renderer; markup in the markdown is escaped, not interpreted. `--watch` prints the listing and re-prints it whenever a markdown file appears, changes or is removed; it runs until interrupted. `--open` requires `--serve` and opens the bound URL in the default browser after the server is listening; combining `--open` without `--serve` is a usage error (exit `2`). `--serve`, `--port` and `--host` are unchanged (`10.94`).

- **10.229** `Result::context(message)` attaches a layer to an error. On `Ok` it returns the receiver unchanged; on `Err` it yields an error whose text is `message: inner`, so repeated calls read outermost first (`outer: reading config: bad digit`). The method is available on both lowerings through one spelling, and an `Err(e)` binding in a `match` _expression_ binds the error message exactly as it does in a `match` statement — the expression form previously bound the host exception and printed a type prefix on the Rust lowering.

- **10.230** `catch_unwind(|| expr)` recovers a panic. The argument is one
  parameterless `||` closure; a language `panic` inside it becomes
  `Err(message)`, and an ordinary return becomes `Ok(value)`. The result is an
  ordinary `Result<T, String>`, so `?`, `context`, `match` and `map` compose
  with it unchanged. Recovery is opt-in: a panic that no `catch_unwind`
  encloses stays fatal, and a panic that has already crossed a host boundary
  (a `PyErr`, a Zig error set) is not recoverable. Python contains the
  `RuntimeFailure` the panic raises; native wraps the body in
  `std::panic::catch_unwind` with a silent hook and re-raises the payload text
  through the module's usual `PyResult` carrier.
- **10.231** A closure body that is a block with statements is rejected on the
  Python backend, because a Python lambda cannot carry statements and dropping
  them would silently change the meaning. A body of one expression, or a block
  whose only content is a tail expression, still lowers to a lambda; a body that
  needs statements must be named as a function.

- **10.232** A workspace is a directory with `polyglot.toml`:

  ```toml
  [workspace]
  members = ["core", "app"]
  ```

  Each member is a directory holding its own `polyglot.toml` with a
  `[package]` table (`name`, `entry`, default entry `src/main.poly`). The
  manifest is read, not decorative: `polyglot workspace list` prints every
  member and its entry, and `polyglot workspace check` translates each entry
  and reports `name: ok` or `name: failed` with the member's first diagnostic,
  exiting 1 if any member fails. A missing member directory, a member without
  its entry file, a duplicate member, or a package name shared by two members
  is a manifest error (exit 2), reported with the manifest path.
  `polyglot new NAME --workspace` writes exactly this layout with `core` and
  `app` members; plain `polyglot new` still writes a single `main.poly` and no
  manifest.

- **10.233** `#[derive(Debug, Clone, PartialEq, Eq)]` is honoured on every
  backend. Native structs emit the matching Rust derive, so `==` compares
  fields, `.clone()` is an independent copy and `{:?}` prints
  `Name { field: value }`; Python structs are dataclasses, and `{:?}` lowers to
  a helper that produces the same shape (strings quoted, nested structs
  recursed, bools as `true`/`false`). Any other trait name in `derive(...)`
  (`Hash`, `Ord`, `Default`, ...) is a translation error naming the unsupported
  trait rather than being silently ignored. `{}` also prints a bool as
  `true`/`false` now, matching the native side.

- **10.234** `#[derive(Copy)]` turns a struct into a value type. It requires
  `Clone` and every field to be a Copy scalar; a `String` (or any owned) field
  is a translation error naming the field and its type. A Copy struct is never
  moved: `let b = a;` followed by uses of `a`, `drop(a)` followed by uses of
  `a`, and passing `a` to a by-value parameter are all legal. Native emits the
  Rust `Copy` derive; the Python backend copies the dataclass at the binding
  and at function entry, so mutating one copy never reaches the other. A copy
  is still shallow by construction, which is sound because the fields are
  scalars. A `mut self` method mutating a Copy receiver is not copied on the
  Python backend.

- **10.235** `PhantomData<T>` is a zero-sized marker a struct may carry as a
  field. The language has no variance or ownership tracking for the marked
  type, so the marker exists only to name a type parameter: it holds no value,
  is `Copy` for every `T` (including `T` that is not `Copy`), and takes part in
  neither moves nor drops. Native lowers it to a `PolyglotPhantom<T>` wrapper
  over `std::marker::PhantomData`, Python to a marker object. Both `{:?}` paths
  print the single word `PhantomData` so a host type path never appears in
  program output. A marker field is not exposed as a Python attribute on the
  native class, because pyo3 cannot convert it.

- **10.236** A user method `fn drop(&mut self)` is the type's destructor.
  Native emits `impl Drop` that calls it, so it runs when the value leaves
  scope, when `drop(x)` is called, or when the callee of a by-value parameter
  returns. Python emits `__del__` with the same rules: `drop(x)` runs it once
  and marks the value, a by-value argument transfers ownership so the callee's
  copy runs it at return, and scope exit runs remaining values in reverse
  creation order. A type with a drop method cannot derive `Copy`; that is a
  translation error on both backends. A `mut self` method whose receiver is
  dropped is still shared by reference on the Python backend.

- **10.237** `Box<T>`, `Rc<T>` and `Arc<T>` are owning pointers. `Box::new`,
  `Rc::new` and `Arc::new` allocate; `*x` reads through the pointer and
  auto-deref reaches the pointee's methods (`boxed.len()` works). A struct may
  hold one as a field. Native maps `Box<T>` to a real `Box`, and both shared
  handles to `std::sync::Arc<T>` because the class must stay `Send`; `Rc`
  promises only single-threaded counting at the language level and
  `Rc::strong_count(&x)` reports the same number on both backends. Python
  stores the value plus a counted handle, and `.clone()` increments the count
  rather than copying the pointee. Pointer fields are not exposed as Python
  attributes on the native class, because pyo3 cannot convert them.

- **10.238** `RefCell<T>`, `UnsafeCell<T>` and `ManuallyDrop<T>` give a value
  interior mutability and manual drop. `RefCell` keeps a runtime borrow state:
  `borrow` returns a read guard, `borrow_mut` a write guard, `*g` reads and
  `*g = v` writes, and a conflicting borrow fails with "already mutably
  borrowed" or "already borrowed". `UnsafeCell::get` returns a writable slot
  with no checks. `ManuallyDrop::new` keeps the value's destructor from
  running; `take` moves the value out and ownership resumes, so a taken value
  drops normally while a value left inside the wrapper is leaked. Native
  implements the first two with a `RwLock` (the class must stay `Send`) and the
  third by making the wrapper's drop forget the value; Python tracks the state
  in the wrapper and suppresses `__del__`.

- **10.239** `AtomicBool`, `AtomicI32`, `AtomicI64`, `AtomicU32`, `AtomicU64`
  and `AtomicUsize` are scalar atomics. `AtomicX::new` builds one, `load`,
  `store`, `fetch_add` and `fetch_sub` take an `Ordering` token and `fetch_*`
  return the previous value. `Ordering::{Relaxed, Acquire, Release, AcqRel,
SeqCst}` is accepted by every backend and carried to the native atomic; with
  one thread it cannot reorder anything observable. A static may hold one.
- **10.240** `Mutex<T>` and `RwLock<T>` hand out guards over one value:
  `Mutex::lock` and `RwLock::write` give exclusive access, `RwLock::read`
  shared access; `*g` reads and `*g = v` writes. A conflicting acquire fails
  with "already locked" instead of blocking, because the language runs one
  thread. Native uses `RwLock` internally (the class must stay `Send`); Python
  tracks the guard state on the wrapper.

- **10.241** `mpsc::channel` returns a `(Sender<T>, Receiver<T>)` pair over
  `i64`. `send(v)` reports whether the value was queued and `recv`/`try_recv`
  return `Option<T>`: because the language runs one thread, a receiver cannot
  wait for a sender that is itself, so `recv` takes whatever is queued and
  yields `None` when empty rather than blocking. Native wraps
  `std::sync::mpsc` and maps both errors to `None`/`false`; Python keeps a
  queue shared by the pair.

- **10.242** `MaybeUninit<T>` is storage that starts without a value.
  `MaybeUninit::<T>::uninit()` creates it empty and `MaybeUninit::new(v)` filled;
  `write(v)` fills it and `assume_init()` reads it back once. Reading before a
  write fails with "read of uninitialised MaybeUninit" on both backends.
  Native uses `Option<T>` inside a wrapper rather than `mem::MaybeUninit`
  because the write and read are safe language operations there, not `unsafe`
  blocks; Python holds a sentinel value.

- **10.243** `thread::spawn` starts a real thread and returns a join handle:
  `join()` waits for it and returns the closure's value. The closure takes no
  parameters and is sent by move, so it may capture locals; a panic in the
  thread surfaces as a panic at `join`. Native uses `std::thread`, Python
  `threading.Thread`.
- **10.244** `Barrier::new(n)` makes `n` threads wait for each other; the
  last to arrive gets `true`, the others `false`. Native wraps
  `std::sync::Barrier`, Python `threading.Barrier`. Sharing a barrier or lock
  between threads goes through `Arc`.

- **10.245** `ptr::alloc(v)` returns a pointer handle to a heap slot;
  `ptr::read(p)` reads it, `ptr::write(p, v)` writes it and `ptr::free(p)`
  releases it. A handle is `Copy`, so assigning one to another binding aliases
  the same slot: a write through either is visible through both. There is no
  address-of operator yet, so a pointer is a handle to a slot rather than
  `&x as *const T`; native keeps a `Box::into_raw` pointer, Python a slot
  object. Reading through a freed pointer is not caught on either backend.

- **11.59** `union` gives one storage several views on Python, C99, Zig and Rust with scalar fields only (8.23.14, 10.255), and `#[no_mangle]` / `extern "C"` make a symbol part of the C ABI — an export from a function with a body, a foreign declaration from one without, resolved at load time (`llabs` from libc in the tests) (8.23.15, 10.256). WASM refuses a union, a foreign declaration and a `#[no_mangle]` export at the declaration instead of lowering the wrong offsets. Fast baseline 4083 passed / 0 skipped, slow 706 passed / 4 skipped.
- **11.64** `#[derive(...)]` now covers `Hash` and `Ord` besides the earlier five traits (8.23.19, 10.261): a hashed struct is a `HashMap` key on both backends, `Ord` compares fields in declaration order, `f64` fields are refused by name, and a hand-written `Clone` or `Debug` takes over from the derive instead of colliding with it. Fast baseline 4117 passed / 0 skipped, slow 713 passed / 4 skipped.
- **11.65** The c99 backend's artifact is now loadable on Darwin (10.262): the library is stamped with an `install_name` of its own name under `@rpath` instead of a temporary path, so a second translation unit links and runs, and the symbol-table tests read `nm` the way each host spells it. `asm!` is scoped to x86-64 hosts (8.23.18, 10.260) rather than breaking three backends on the arm64 CI runner with an assembler message. Fast baseline 4118 passed / 0 skipped, slow 713 passed / 4 skipped.
- **11.66** `pylint -E` becomes the third static gate (9.24), after ruff's lint and format checks, in `tools/finish.py`, `make check` and CI. `pylint` had been a declared dev dependency that nothing ran: enabling errors and fatals only, with no repository-wide disable list and with `inspect.CO_*` and the five `sys.monitoring` entry points declared by name as generated members, produced 45 findings across twelve files once the vendored `.venv` and build trees were excluded. Two were real defects: the type inferrer called `self._infer_block` on a `while let` body, a method that is named `_walk_block`, so every `while let` raised `AttributeError` before it could report a diagnostic; and the Zig backend passed the source line to a keyword-only `_fail` positionally, so a bodyless function without an `extern` ABI raised `TypeError` instead of a located `E003`. The rest were true statements about the code and were fixed rather than muted: `_fail` helpers that always raise are now `NoReturn`, `get_backend` declares the two keywords its native half accepts through `@overload`, four tests assert the type they had been assuming of a dictionary value, and two suppressions remain, each scoped to a function and each naming its reason. Three tests in `tests/test_finish_script.py` keep the gate from drifting out of the three lists, and `pyproject.toml` is asserted to carry no `disable` key. Fast baseline 4122 passed / 0 skipped, slow 714 passed / 4 skipped.
- **11.67** The three-way parity stage names a backend it cannot run instead of reporting a divergence on it (9.20, issue #5). The stage had been asking for `wasm` while both CI jobs installed `.[dev]`, which excludes `wasmtime`: every case recorded `E007` as an error outcome, the comparison read `14` against `None` as a mismatch, and two weeks of investigation went into the harness instead of the install line. CI now installs `.[dev,wasm]`, `scalar-add` at seed 2026 is pinned to the number arithmetic gives rather than only compared across backends, and `run_three_way_parity` raises `ParityRequirementError` before the first case when a requested backend's runtime is absent — the CLI prints one line and exits 2, so the absence cannot be expressed as an integer difference and cannot be recorded as a skip that lets the job pass. Fast baseline 4125 passed / 0 skipped, slow 714 passed / 4 skipped (at the parity check).
- **11.68** `Pin<T>` lands with the place rule it needs (8.23.20, 10.263): `Pin::new` moves a value in, `*p` reads a `Copy` value and refuses to move anything else out with `E009`, and `&mut *p` is refused with its own sentence. The rule lives in the shared move checker, so the python and native backends reject the same program with the same five lines, and the type is refused by name on c99, zig and wasm — zig used to accept the declaration, reach its emitter and fail as "Zig build-lib failed", which named nothing. Fast baseline 4135 passed / 0 skipped, slow 717 passed / 4 skipped.
- **11.76** Batch B added seven ordinary surfaces without adding a lane: float
  constants and predicates (8.23.28), `LinkedList`/`FrozenSet`/`BitSet`
  (8.23.29), `..<` and a length-returning `count()` (8.23.30), format strings
  (8.23.31), a method call on an integer literal (8.23.32), exceptions with
  `raise`/`catch`/`cause` and a positioned `panic` (8.23.33), and `transpose()`
  (8.23.34). Each was accepted only after a real CLI run, and each refusal is by
  name: `FrozenSet`, `BitSet` and `freeze()` are `E007` on native, the
  exception declaration, `raise` and `catch` are `E007` on native, named on zig
  and wasm, and the c99 lane names the item. See 10.271-10.277.
- **11.82** The scope walk reaches the two places that had been guessing. The
  language server's completion now offers the enclosing function's locals,
  parameters and type parameters with their declared types (10.314) instead of
  only module symbols; and `polyglot refactor --rename --at` renames one binding
  and proves the edit by re-walking the result (10.315), which is the first
  `--apply` in this project that cannot silently rename the wrong `x`. The
  lexical, project-wide `rename` command keeps its job — an `item`'s uses
  include `Path` segments the scope walk does not read — so the two commands
  state different capabilities rather than one growing into the other. See
  10.306, 10.315.
- **11.81** The language server answers hover for a local, and asks by offset.
  A local has no `Symbol`, so hover on `x` in `x + 1` used to say nothing; it now
  states the declaration, the binder kind, the enclosing function and the
  declaration position, and it declines the type question instead of inventing
  one when the `let` carries no annotation (10.309). `definition`,
  `references`, `rename` and hover all locate their binding through
  `spans.binding_at_offset()` (10.308) rather than by passing a column: an editor
  position is UTF-16 and a column here is a character count, so a line with a
  character outside the BMP would have put the two out of step. The
  public surface is unchanged — this closes the gap between what `definition`
  already knew and what hover was willing to say. See 10.306, 11.80.
- **11.80** The scope walk now answers *which* binding a use means, and the
  language server uses that answer. `definition` on a local variable used to
  return nothing — `Symbol` knows module declarations only — and `rename` had to
  rewrite every identifier of that spelling in the file, which is wrong the
  moment two functions each declare `x`. `bindings()` gives each binder its own
  use list, so `definition` jumps to the `let`, `references` lists exactly the
  uses of the clicked binding, and `rename` rewrites only those; a function or
  type still renames lexically, because its uses include `Path` segments the walk
  does not read. `referencesProvider` is advertised for the first time. See
  10.306, 11.79.
- **11.79** The python lane's identifier check is scope-aware. The program-wide
  name set could not tell that `w` is bound in one function and used in another,
  so `fn width() { let w = 4; }` and `fn main() { println!("{}", w); }` passed
  `check` and died with `NameError`. `compiler/analysis/scope.py` walks the
  program with a lexical scope per block, `for`, `match` arm, closure, `if let`,
  `while let`, `catch` handler and `guard let`, and the translator refuses the
  `Ident` nodes it cannot place; the host vocabulary (`split`, `write_text`) is
  the same table the callee check already used, so the free-function spelling of
  a method still resolves. `tools/name_resolution.py` prints the same answer over
  a tree of programs and `make name-resolution` runs it on `examples` and
  `stdlib`. `tools/spec_order.py` keeps entry numbers unique under the
  append-only rule of section 0, which is how the duplicate `9.9.2` was found;
  the CLI's floor check became 9.9.4. The two python paths are now described in
  `docs/reference-lane.md`, including what must be true before the reference can
  retire. Limits are 10.305.
- **11.78** Method lookup now walks `impl Deref` (8.23.25, 10.304). `w.push(4)`
  on a wrapper over `Vec<i64>` used to reach the host as `dataclass.push` and
  die with an `AttributeError` the CLI could only re-label; the call now
  resolves on the target, a method the wrapper declares still wins, and `w[3]`
  indexes through the same step. The translator's `int()` grew the guard the
  skip table asked for: a value the checker could not type converts through a
  helper that names the value and carries the call site instead of raising
  `TypeError: int() argument must be a string...`. The two lanes that refused
  the `for v in vec` shape now run it: zig types an unannotated `vec![...]` as
  the vector it is rather than as an `i64` tuple, prints `{}` holes by the
  argument's type instead of passing the format through verbatim, and carries
  `PolyVec.from`; c99 accepts `Vec::new()` / `Vec::with_capacity(..)` when an
  annotation pins the element type and refuses it by name when none does.
  Three cases in `tests/test_tier3_deref.py`, one in
  `tests/test_conversion_diagnostics.py`, three in `tests/test_c99_backend.py`,
  three in `tests/test_zig_containers.py`.
- **11.77** Batch C opened the advanced language surface (8.23.35-8.23.38,
  10.278-10.281): `static` as storage with a working `static mut`, `move`
  closures that snapshot at creation, `BinaryHeap` as a max-heap beside the
  ordered `BTreeMap`, and `OnceLock` for a once-initialised static. The batch
  also fixed a real folder defect — a `static mut` had been folded into a
  constant, so the CLI counted `0, 1, 1`. `static mut` is python-lane only and
  every other lane names it. See 10.278-10.281.
- **11.75** Six surfaces now agree across the lanes (8.23.27, 10.270): a
  `try { .. }` block yields `Result` and keeps its own `?`, `const fn` parses
  and folds a literal call into the generated source, `(a, ..rest)` binds the
  tail and `(a, ..mid, d)` reads `d` from the end, `VecDeque` is a real queue
  on the python and native lanes, and a struct used for `<` or as a map key
  without the matching derive is `E001` at the expression instead of a
  positionless `TypeError`. Verified by `tests/test_tier3_batch_a.py` (22
  cases); `make core` reports 568 passed, 22 skipped; the four refusals were each
  checked against a deliberately broken translator (the `Ok(Ok(5))` wrap, the
  trailing tuple index, and the disabled const fold each turn that module red).

- **11.74** `polyglot test --generate` can now run what it used to skip (8.23.26,
  10.269). `--timeout 1` on a `while` loop that never returns kills the shard and
  prints `TIMEOUT shard 0`, exiting 1 in about a second; `--parallel 4` on a
  four-function file prints the same `21 case(s) … 21 passed` line as a serial
  run, and a file with a failing case prints the same `FAIL` lines in the same
  order under `--parallel 3` (the test compares the whole rendered report, not
  just the counts). An E001 still prints its five lines under `--parallel`.
  Seven cases in `tests/test_tier3_test_worker.py`.
- **11.73** `*value` now projects through `impl Deref` (8.23.25, 10.268). `*w` on a
  wrapper with `Target = i64` printed `Wrap(inner=5)` before this and `5` now;
  `*w + 1` prints `6`. A reference and the owned wrappers are unchanged. Four
  cases in `tests/test_tier3_deref.py`, one of which records the divergence the
  slice deliberately keeps: `*p` on a struct without `Deref` returns the value
  instead of Rust's refusal.
- **11.72** The frame now has drivers (8.23.24, 10.267): `sleep_ms(30).await` really
  sleeps (measured), `spawn` hands back a handle whose value arrives through
  `await`, `select!` returns the first arm and cancels the loser (its trailing
  print never runs), and `async fn -> Result` carries a `Result` through `?`
  (`Ok(3)`). Six cases in `tests/test_tier3_async_drivers.py` pin them. The
  native lane is unchanged: its reactor exists but the language surface does not
  map these names, which the skip table now says per row.
- **11.71** The async frame is real on the python lane (8.23.23, 10.266). `expr.await`
  parses (it was `expected field or method name after '.'`), `await` inside an
  `async fn` lowers to `ast.Await` instead of the old unconditional refusal, and
  `block_on` drives a coroutine to its value — `a + b` over two awaits prints
  `14`. The interleaving test does not just check the numbers: two frames that
  each `yield_now().await` between two prints produce `ping-start`,
  `pong-start`, `ping-end`, `pong-end`, which is the order a driver that never
  suspends cannot produce. Five cases in `tests/test_tier3_async_frame.py` pin
  that, the refusal sentence, and that a called `async fn` is a coroutine. Not
  included, and named in `docs/remaining-work.md`: spawn, cancellation,
  `select!`, timers.
- **11.70** `count()`, `flat_map()` and `BTreeSet` work, and `[a, ..rest]` parses
  (8.23.22, 10.265). `iter().count()` used to reach the receiver and fail as
  `list_iterator.count()`; `flat_map` was not registered at all; `BTreeSet::new()`
  lowered to a bare `new()` while `HashSet::new()` was `set()`; and a named rest
  pattern was a parse error although the lowering already handled it. Seven cases
  in `tests/test_tier3_collections_and_patterns.py` pin the values, and two
  cross-backend cases were added (they need a Rust host to run, so this machine
  reports them unavailable rather than agreeing).
- **11.69** Tier 2 closes with the semantics it had been claiming (8.23.21, 10.264). A
  borrow owns its place until the last use of the holder: a second `&mut`, a use of a
  place under a live `&mut`, a returned `&local` and a return that does not match the
  promised lifetime are `E009` before lowering. An `impl` owes its trait and a call owes
  its bound, checked in `backends/trait_conformance.py` from the shared `check_moves` so
  both lanes print one headline. `Rc`, `Arc` and `Cell` run on the Python lane, and an
  `Rc`/`Cell`/`RefCell` captured by `thread::spawn` is `E001`. Scopes drop where Rust
  drops — at a block exit and before `break`/`continue`/`return`, reverse order — and
  `mem::forget` counts as a move. `for x in &v` holds its borrow for the whole body, so
  `v.push(1)` inside it is `E0502`. The four new modules (`test_tier2_borrow_regions`,
  `test_tier2_drop_order`, `test_tier2_memory_model`, `test_tier2_control_flow_borrows`)
  and two fixes (`test_tier2_traits`, `test_tier2_container_construction`) run in the
  core lane; `tests/consistency-cases.json` grew from 10 to 16 cases with both lanes in
  agreement. Fast baseline 4144 passed, 62 skipped (`pytest -q`), core 539 passed / 22
  skipped; slow 717 passed.
- **11.63** `asm!` now runs on three backends from one contract (8.23.18, 10.260): the template, the placeholder numbering and the read-write output convention are shared, and only the spelling differs — gcc's `%k`, zig's `%[ok]` with a clobber struct, rust's `{k}` with `options(att_syntax)`. The python and wasm backends refuse the call by name. Fast baseline 4117 passed / 0 skipped, slow 713 passed / 4 skipped.
- **11.62** Lanes and masks land as `Vector<T, N>` / `Mask<N>` on the python and native backends, which agree lane for lane (8.23.17, 10.259); the other three refuse the type by name instead of lowering it into something else. Masked memory accesses are explicitly out of scope. Fast baseline 4117 passed / 0 skipped, slow 713 passed / 4 skipped.
- **11.61** An annotated `[T; N]` binding now lowers to a Rust array on the native backend instead of a `vec![...]` that never unified with `[T; N]`, and array indices that are not `usize` are converted, so `a[i]` with `i: i64` compiles (10.258). This is the gap that kept the vector row out of reach: before it, four of the five backends rejected fixed-size arrays outright, so no lane-based construct could be built on them. Fast baseline 4092 passed / 0 skipped, slow 709 passed / 4 skipped.
- **11.60** `Condvar` pairs with `Mutex` under a sticky notification model (8.23.16, 10.257); the native `Mutex` also stopped rewrapping `RwLock`, so `*m.lock()` reads and writes through a real `std::sync::MutexGuard`-shaped guard instead of failing to compile, and the c99 and zig backends now name the thread layer they do not have. Fast baseline 4092 passed / 0 skipped, slow 709 passed / 4 skipped.
- **11.58** `ptr::alloc`/`read`/`write`/`free` give a `Copy` handle to one heap slot (10.245).
- **11.57** `Barrier::new(n)` makes threads meet and reports the last arrival (10.244).
- **11.56** `thread::spawn` starts a real thread and `join` returns its value (10.243).
- **11.55** `MaybeUninit<T>` starts empty, takes one write and one read, and fails on a read before the write (10.242).
- **11.54** `mpsc::channel` carries `i64` between a sender and a receiver without blocking (10.241).
- **11.53** `Mutex` and `RwLock` hand out exclusive and shared guards that never block on the single thread (10.240).
- **11.52** Scalar atomics take an `Ordering` token and report the same values on both backends (10.239).
- **11.51** `RefCell`, `UnsafeCell` and `ManuallyDrop` provide runtime-checked interior mutability and suppressed drop (10.238).
- **11.50** `Box<T>`, `Rc<T>` and `Arc<T>` read through, clone with a count and hold struct fields on both backends (10.237).
- **11.49** A user `drop(&mut self)` method runs at scope exit, on `drop(x)` and at the return of a by-value callee on both backends (10.236). Fast baseline 3802 passed / 90 skipped, slow 680 passed / 4 skipped.
- **11.48** `PhantomData<T>` is carried as a zero-sized marker on both backends (10.235). Fast baseline 3798 passed / 90 skipped, slow 676 passed / 4 skipped.
- **11.47** `#[derive(Copy)]` is a move-checker fact and a value-copy on both backends (10.234). Fast baseline 3796 passed / 90 skipped, slow 674 passed / 4 skipped.
- **11.46** `#[derive(Debug, Clone, PartialEq, Eq)]` is honoured on both backends and `{:?}` prints the same shape (10.233). Fast baseline 3792 passed / 90 skipped, slow 670 passed / 4 skipped.
- **11.45** `polyglot.toml` workspaces are read by `new --workspace`, `workspace list` and `workspace check` (10.232). Fast baseline 3788 passed / 90 skipped, slow 667 passed / 4 skipped.
- **11.44** `catch_unwind` turns a panic into an `Err` value on both backends, and the Python backend rejects closure bodies that carry statements instead of dropping them (10.230, 10.231). Fast baseline 3782 passed / 90 skipped, slow 667 passed / 4 skipped.
- **11.43** `Result::context` builds a message chain on both backends, and an `Err(e)` arm in a match expression now binds the message rather than the host exception (10.229). Fast baseline 3777 passed / 90 skipped, slow 663 passed / 4 skipped.
- **11.42** `docs --export` builds a self-contained HTML bundle, `docs --watch` re-lists on file changes, and `docs --serve --open` opens the bound URL; `--open` without `--serve` exits `2` (10.228). Fast baseline 3773 passed / 90 skipped, slow 659 passed / 4 skipped.
- **11.41** `visualizer --theme`, and the bookkeeping surfaces (`telemetry --section hotpatch`, the `check` flag combinations, the visualizer's host/port/no-open/verbose) are covered by tests instead of standing rows in the skip table (10.227). Fast baseline 3768 passed / 90 skipped, slow 659 passed / 4 skipped.
- **11.40** `bench` gains `--iterations` (alias of `--rounds`), `--warmup`, `--profile` and `--compare`, each informational and none introducing a threshold (10.226). Fast baseline 3763 passed / 90 skipped, slow 659 passed / 4 skipped.
- **11.39** `#[verify]` is consumed by a compile-time gate: the marked function must lie in Frame H's bounded scalar subset and its symbolic exploration must be complete and proved, otherwise compilation stops with `E002`/`E003`; the CLI now anchors sibling packages on `sys.path` so the formal frame is importable from any working directory (10.225). Fast baseline 3757 passed / 90 skipped, slow 658 passed / 4 skipped.
- **11.38** `test --generate --filter` narrows cases by function name and reports the functions it skipped for that reason (10.224). Fast baseline 3750 passed / 90 skipped, slow 658 passed / 4 skipped.
- **11.37** v0.4.0 closes the Result/Option combinator tranche: `Option::filter` binds its closure by reference on the Rust lowering (10.222), `Err(e)` in a `match` arm binds the error text rather than the `PyErr` display, and `?` across mixed carriers is rejected by one shared check with the same `E003` text on both backends instead of a Python `AttributeError` and a rustc `E0277` (10.223). `tests/test_combinators.py` pins the chains, the message parity and the mixed rejection. Fast baseline 3747 passed / 90 skipped, slow 658 passed / 4 skipped.

## 12. Conformance Status

This section records the conformance status of the reference implementation against the acceptance criteria in Sections 1–9. It is informative with respect to requirements and normative with respect to conformance reporting. It does not modify any requirement in Sections 1–9.

Status values: **Pass**, **Partial**, **Fail**, **Blocked (environment)**.

### 12.1 Test suite baseline

As recorded in this session, under Python 3.14.8:

- `pytest -q`: 6534 passed, 5 skipped, 874 deselected, 6557 collected, 3
  `xfail`, one full
  run on 2026-12-30 at `5120e25` (thirty-three minutes at
  `-n auto` on an 8-core VM with `cargo` found on `PATH`; 15 of the 6557
  fail on that tree, listed under "known reds" below, so the passing count
  is what the badge states and the gate is not claimed green). The run predates the `std:selenium`
  expansion merged at `961c4c3`: a collect-only recount there selects 6229
  cases (50 more than the run above), and `tests/test_stdlib_selenium.py` on
  this host reports 145 passed,
  1 skipped and 2 failed — both `real_seam` cases stop at
  `error[E003]: type mismatch: expected an indexable container, found
  &Vec<char>` (line 793 of their probe program). Those cases are not part of
  the figures above, and nothing in the `std:re` or baseline work touches them.
  One more case, a 2,000-match `sub` on a 4,000-character subject, arrived with
  the `std:re` performance follow-up after the run, and the 35 cases of `std:re`
  v0.3 (named groups, `(?:…)`, the shorthand classes, the `x` flag, `sub_n`,
  `split_keep`, `ReCache`, `trace` and the literal prefix) came after that, and
  the 23 cases of `std:re` v0.4 (counted repetition, backreferences and the
  group-numbering fix) came after those, and the ten selenium cases in `426caa9`
  after that, and the 29 cases of `std:re` v0.5 (lookahead, fixed-width
  lookbehind, `\b`/`\B` and `(?#…)`) after those, so this tree selects 6,557
  cases (7,431 collected, 874 deselected);
  the 63 cases generated from the bug
  records (`tests/cases/bug/`) are part of that count: they ran as `xfail` while
  the defect was open and pass once it is fixed. The six records found by
  probing the R1/R2 surfaces, once pinned by `xfail` in
  `tests/test_probe_regressions.py`, are ordinary tests now that the rules
  landed. The
  separate `-m jit` (95) and `-m integration` (9) suites are deselected by
  default.
- Known reds on `5120e25`, the run above — 15 of the 6,557, named so the gate is
  not read as green:
  `tests/fuzz_properties/test_lane_agreement.py::test_arithmetic_agrees` (the
  worker is OOM-killed on this host, and the same case is killed at the
  previous merge base, so it is a host limit rather than a language result);
  `tests/test_zig_containers.py` (3 cases: `push`/`len`/index, growth past the
  initial capacity, and per-iteration `deinit` in a local scope);
  `tests/test_std_iter_stdlib.py` with `[zig]` (3 cases: the `std:iter` helpers,
  `chain`/`take`, and `skip`/`enumerate` on that lane);
  `tests/test_stdlib_path_time.py` (5 native cases, all
  `error[E004]: \`?\` couldn't convert the error to \`TimeError\`` from the
  typed `Result` propagation in the Rust-native lane);
  `tests/test_fast_fuzz.py::test_targeted_seeds_reach_their_missing_ir_labels`
  and two `tests/test_fuzz_templates.py` cases (the template and seed gates);
  and `tests/fuzz_properties/test_lane_agreement.py::test_a_generated_program_agrees`,
  which reports the `defer` ordering divergence tracked in
  `docs/skipped-items.md` (`defer { total = total + 255; }` before
  `return total` answers 516 on the lane and 261 in the reference lane).
- `pytest -q -m "slow and not jit and not integration"`: 750 selected on this
  tree; the run at `e8f7288` reported 742 passed, 5734 deselected, with 5
  skipped and 3 failed. Two of those three native (cargo + pyo3) gaps are
  addressed in codegen and covered by native-marked tests: a `&mut i64`
  parameter now stays on a Rust-side function instead of being exported, and a
  generator lowers to `PolyglotGenerator<T>` with `resume`/`send`/`yield`
  lowering. The third gap, an unannotated block whose two `Result` arms never
  unify, remains open. NOTES records the original failures.

The fast lane is the Python-only lane: native (cargo), Zig and WASM tests carry
`slow` automatically (`conftest.py`), except the `test_native_skeleton` canary
module and one real `subprocess` CLI call. CLI assertions call `api.cli.main()`
in-process, so a fresh interpreter is no longer paid per assertion. The split
keeps a broken lowering inside the inner loop while the toolchains themselves are
verified in the slow lane, which is also where CI installs Rust and Zig.

The four previously failing Zig SIMD/parallel C-ABI cases in `tests/test_zig_backend.py` and `tests/test_auto.py` now pass: the generated wrappers use `extern struct` vector parameters/returns, the `std` import is emitted once, and stale zero-byte dylibs are evicted and rebuilt. The counts were re-measured after the bugs.md audit (BUG-01–BUG-50), the priority feature batch (`vec!`, `String::from`, lazy `unwrap_or_else`, `std:fs`, expression-position `if let`, the extended entry API, multi-recursion termination proofs, expanded stdlib helpers, and structured diagnostics/fix hints), the 100-function framework registry with its ten frame test suites, the differential fuzzer / release gate / telemetry / packaging suites, the completed 1,000-function rollout (all ten batches, 1000 functions), the speculative JIT / WASM production / hard compiler-runtime frames with their focused suites, WASM compile-time aggregate specialization with shared `E001`–`E008` preflight diagnostics, the full three-way parity matrix (12/12 cases on all three backends with zero skips), the `hard-frames-parity` release-gate stage, and the Zig-exclusive intrinsics batches (`tests/test_zig_special.py`, 34 cases), the bounded syntax/diagnostics/codegen batches of 8.23 (`tests/test_syntax_batch.py`, `tests/test_codegen_batch.py`, the extended native Vec/String/map suites, and the LSP/flow/runtime-failure suites), replacing the earlier stale baseline.

- **12.1.1** The numbers above are from the current repository state at the time of writing. They MUST be updated whenever the test suite changes. The summary counts in 12.2.0 are derived from the 12.2 table below and MUST be recomputed whenever a row changes.
- **12.1.2** A criterion marked **Blocked** is not a conformance failure; it is a dependency on the test suite baseline being restored. The baseline is now restored; Blocked criteria have been re-evaluated in 12.2 and any that remain are marked **Partial** with a note recording what is still unverified.
- **12.1.3** `README.md` MUST record the same baseline as 12.1 before a conformance claim is made. See 12.3.

### 12.2 Acceptance criteria status

This table covers Tier 1 conformance and the Section 9 delivery criteria. Sections 8.13–8.22 (research surfaces) and Section 13 (JIT/WASM/hard frames) are covered by their own focused suites and are outside this table's scope.

**12.2.0** Summary: 78 Pass, 3 Partial, 0 Fail, 0 Blocked.

**12.2.1** **Partial** means at least one test exists and passes, but the criterion is not fully covered. The Note column MUST state what is missing. A criterion marked **Partial** with the note "Tests not yet recorded" means the test may exist but is not traceable to a named test in `NOTES.md` or `tests/`. Such a criterion MUST be reclassified as **Fail** if, on inspection, no such test exists.

| Section | Criterion                                                                             | Covers clause             | Status  | Note                                                                                                                                                                                                                                                                                                                                                                |
| ------- | ------------------------------------------------------------------------------------- | ------------------------- | ------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 1       | Each Platform-defined feature has a test                                              | 1.7                       | Pass    | Box pattern native rejection covered by `tests/test_native_n2a_patterns.py::test_pattern_box_native_rejected`                                                                                                                                                                                                                                                       |
| 1       | No platform difference outside Section 8                                              | 1.6                       | Pass    | —                                                                                                                                                                                                                                                                                                                                                                   |
| 2       | Parity test per Normative type                                                        | 2.1–2.3                   | Pass    | —                                                                                                                                                                                                                                                                                                                                                                   |
| 2       | Negative-index and out-of-range tests                                                 | 2.4.2                     | Pass    | Python backend covered                                                                                                                                                                                                                                                                                                                                              |
| 2       | Native rejects `i64` index without conversion                                         | 2.4.4                     | Pass    | `tests/test_n7_usize.py::test_native_i64_index_requires_explicit_cast`                                                                                                                                                                                                                                                                                              |
| 2       | Every Deferred requirement in Section 10                                              | 2.5, 2.7                  | Pass    | 2.5 and 2.7 remain recorded as Deferred                                                                                                                                                                                                                                                                                                                             |
| 2       | Range loop variable preserves the range element type                                  | 2.4.14                    | Pass    | `tests/test_n7_usize.py::test_native_range_variable_inherits_usize_type`, `::test_python_range_variable_inherits_usize_type`                                                                                                                                                                                                                                        |
| 2       | Parser accepts `#[terminates]`                                                        | 2.8.1                     | Pass    | `tests/test_m10_termination.py::test_terminates_attribute_is_parsed_on_and_off`                                                                                                                                                                                                                                                                                     |
| 2       | AST carries the termination flag                                                      | 2.8.1                     | Pass    | `tests/test_m10_termination.py::test_fn_decl_terminates_flag_is_preserved_in_ast`                                                                                                                                                                                                                                                                                   |
| 2       | Checker accepts bounded `for` loops                                                   | 2.8.3                     | Pass    | `tests/test_m10_termination.py::test_python_terminating_patterns_execute`, `::test_native_terminating_patterns_execute`                                                                                                                                                                                                                                             |
| 2       | Checker accepts decreasing `while` variants                                           | 2.8.3                     | Pass    | `tests/test_m10_termination.py::test_python_terminating_patterns_execute`, `::test_native_terminating_patterns_execute`                                                                                                                                                                                                                                             |
| 2       | Checker accepts decreasing recursion                                                  | 2.8.3                     | Pass    | `tests/test_m10_termination.py::test_python_terminating_patterns_execute`, `::test_native_terminating_patterns_execute`                                                                                                                                                                                                                                             |
| 2       | Checker rejects non-decreasing recursion                                              | 2.8.4                     | Pass    | `tests/test_m10_termination.py::test_python_non_terminating_patterns_rejected`, `::test_native_non_terminating_patterns_rejected`                                                                                                                                                                                                                                   |
| 2       | Checker rejects increasing `while` variants                                           | 2.8.4                     | Pass    | `tests/test_m10_termination.py::test_python_non_terminating_patterns_rejected`, `::test_native_non_terminating_patterns_rejected`                                                                                                                                                                                                                                   |
| 2       | Checker rejects `loop` without `break`                                                | 2.8.4                     | Pass    | `tests/test_m10_termination.py::test_python_non_terminating_patterns_rejected`, `::test_native_non_terminating_patterns_rejected`                                                                                                                                                                                                                                   |
| 2       | Both backends produce the same termination error                                      | 2.8.5                     | Pass    | `tests/test_m10_termination.py::test_termination_error_message_is_backend_identical`                                                                                                                                                                                                                                                                                |
| 2       | Unannotated functions are not checked                                                 | 2.8.2                     | Pass    | `tests/test_m10_termination.py::test_checker_ignores_unannotated_functions`, `::test_python_unannotated_recursion_compiles_without_running`, `::test_native_unannotated_recursion_compiles_without_running`                                                                                                                                                         |
| 3       | Parity test per mutability rule                                                       | 3.1–3.3                   | Pass    | —                                                                                                                                                                                                                                                                                                                                                                   |
| 3       | Native code preserves declared mutability                                             | 3.4                       | Partial | No dedicated test name recorded in NOTES                                                                                                                                                                                                                                                                                                                            |
| 4       | Numbered test per pattern form                                                        | 4.1                       | Pass    | N2a batches 1–5                                                                                                                                                                                                                                                                                                                                                     |
| 4       | Rejection tests with error class and location                                         | 4.3, 4.6                  | Pass    | —                                                                                                                                                                                                                                                                                                                                                                   |
| 4       | Exhaustiveness-diagnostic test                                                        | 4.2                       | Pass    | Diagnostic text asserted in `tests/test_spec_conformance.py`                                                                                                                                                                                                                                                                                                        |
| 5       | Synchronous `?` parity test                                                           | 5.2                       | Pass    | —                                                                                                                                                                                                                                                                                                                                                                   |
| 5       | Async `?` documented                                                                  | 5.3                       | Pass    | 8.5.3                                                                                                                                                                                                                                                                                                                                                               |
| 5       | Type-aware `Option::map`, `Result::map`, and `Vec::map` dispatch                      | 5.7                       | Pass    | `tests/test_tier1_option_result_map.py`                                                                                                                                                                                                                                                                                                                             |
| 5       | Platform-defined test for each of `is_ok`, `is_err`, `map_err`, `ok_or`, `ok_or_else` | 5.8                       | Pass    | `tests/test_n9_result.py` contains a dedicated test per combinator and backend                                                                                                                                                                                                                                                                                      |
| 6       | Native async free-function test                                                       | 6.4                       | Pass    | —                                                                                                                                                                                                                                                                                                                                                                   |
| 6       | Async embedding test                                                                  | 6.4                       | Pass    | —                                                                                                                                                                                                                                                                                                                                                                   |
| 6       | Python async free-function test                                                       | 6.4.1                     | Partial | Synchronous execution asserted indirectly                                                                                                                                                                                                                                                                                                                           |
| 6       | Native async `&self` / `&mut self` impl-method tests                                  | 6.4                       | Pass    | `tests/test_native_n5.py::test_native_async_impl_method`; borrow-guard lowering in `tests/test_known_limitations.py::test_async_mut_self_method_native_codegen_uses_borrow_guard`                                                                                                                                                                                   |
| 6       | Deferred items in Section 10                                                          | 6.4, 6.5                  | Pass    | 10.8 (by-value receivers); 10.7 retired because `while let` is supported                                                                                                                                                                                                                                                                                            |
| 7       | Function table with status markers                                                    | 7.2                       | Pass    | 7.2.1–7.2.8                                                                                                                                                                                                                                                                                                                                                         |
| 7       | No Platform-defined function lacks Section 10 entry                                   | 7.3                       | Pass    | 10.13–10.18, 10.20                                                                                                                                                                                                                                                                                                                                                  |
| 7       | HashMap supported methods, type sets, and dictionary boundary                         | 7.2.6–7.2.7, 8.10.1       | Pass    | `tests/test_n8_hashmap.py`                                                                                                                                                                                                                                                                                                                                          |
| 7       | HashMap `get_mut` reference at native Python boundary                                 | 8.10.2                    | Partial | Native returns an owned copy because the input map is passed by value; see 10.20                                                                                                                                                                                                                                                                                    |
| 8.1     | Native overflow test                                                                  | 8.1.1                     | Pass    | `tests/test_native_n8_types.py::test_native_overflow_wraps`                                                                                                                                                                                                                                                                                                         |
| 8.1     | Python arbitrary-precision/overflow test                                              | 8.1.2                     | Pass    | `tests/test_m4_integers.py::test_i128_u128_above_2_64_python` exercises values above 2^64; `tests/test_native_n8_types.py::test_python_overflow_wraps` covers typed wrapping                                                                                                                                                                                        |
| 8.1     | Float-to-int `as` cast documented and tested                                          | 8.1.5                     | Pass    | `tests/test_m4_integers.py::test_float_to_int_truncates_toward_zero_both_backends`, `::test_float_to_int_range_difference_is_documented`                                                                                                                                                                                                                            |
| 8.1     | `char` casts documented and tested                                                    | 8.1.6                     | Pass    | `tests/test_m4_integers.py::test_char_as_i64_both_backends`, `::test_python_integer_as_char_invalid_code_points`, `::test_native_integer_as_char_other_widths_rejected`                                                                                                                                                                                             |
| 8.1     | `bool` casts documented and tested                                                    | 8.1.7                     | Pass    | `tests/test_m4_integers.py::test_bool_as_i64_both_backends`, `::test_python_i64_as_bool`, `::test_native_i64_as_bool_rejected`                                                                                                                                                                                                                                      |
| 8.2     | Native async test                                                                     | 8.2.2                     | Pass    | `tests/test_native_n5.py::test_native_async_add`, `::test_native_async_identity`                                                                                                                                                                                                                                                                                    |
| 8.2     | Cross-thread await test for Send captures                                             | 8.2.3                     | Pass    | `tests/test_native_n5.py::test_native_async_send_add_across_threads`; main-thread parity in `::test_native_async_send_add_on_main_thread`                                                                                                                                                                                                                           |
| 8.3     | Python Box pattern test                                                               | 8.3.1                     | Pass    | —                                                                                                                                                                                                                                                                                                                                                                   |
| 8.3     | Native rejection test                                                                 | 8.3.2                     | Pass    | `tests/test_native_n2a_patterns.py::test_pattern_box_native_rejected` (parametrized over five Box pattern forms)                                                                                                                                                                                                                                                    |
| 8.4     | Python payload slice test                                                             | 8.4.1                     | Pass    | —                                                                                                                                                                                                                                                                                                                                                                   |
| 8.4     | Native limitation test                                                                | 8.4.2                     | Pass    | —                                                                                                                                                                                                                                                                                                                                                                   |
| 8.5     | Synchronous `?` parity test                                                           | 8.5.1                     | Pass    | —                                                                                                                                                                                                                                                                                                                                                                   |
| 8.5     | Async `?` documented                                                                  | 8.5.3                     | Pass    | —                                                                                                                                                                                                                                                                                                                                                                   |
| 8.5     | Native `Result::and_then` and `Result::or_else`                                       | 8.5.4                     | Pass    | `tests/test_n9_result.py::test_native_result_and_then_and_or_else`                                                                                                                                                                                                                                                                                                  |
| 8.5     | Platform-defined test for `Result::is_ok`, `is_err`, `map_err`                        | 8.5.5                     | Pass    | Dedicated Python and native tests in `tests/test_n9_result.py`                                                                                                                                                                                                                                                                                                      |
| 8.5     | Platform-defined test for `Option::ok_or`, `ok_or_else`                               | 8.5.6                     | Pass    | Dedicated Python and native tests in `tests/test_n9_result.py`                                                                                                                                                                                                                                                                                                      |
| 8.6     | `Vec::len()` parity test                                                              | 8.6.1                     | Pass    | `tests/test_n7_usize.py::test_python_explicit_len_cast_and_usize_return`, `::test_native_explicit_len_cast_and_usize_return`                                                                                                                                                                                                                                        |
| 8.6     | Range-validation tests                                                                | 8.6.2–8.6.3               | Pass    | `tests/test_n7_usize.py::test_python_usize_cast_overflow_raises`, `::test_python_backend_target_width_is_instance_scoped`                                                                                                                                                                                                                                           |
| 8.7     | Native parse failure test                                                             | 8.7.1                     | Pass    | `tests/test_spec_conformance.py::test_native_invalid_literal_parse_fails_during_compile`, `::test_native_dynamic_parse_failure_remains_a_runtime_error`                                                                                                                                                                                                             |
| 8.7     | Python `ValueError` test                                                              | 8.7.2                     | Pass    | `tests/test_spec_conformance.py::test_python_invalid_literal_parse_raises_value_error`, `::test_python_dynamic_parse_failure_raises_value_error`                                                                                                                                                                                                                    |
| 8.7     | Parity on successful parse                                                            | 8.7.3                     | Pass    | `tests/test_spec_conformance.py::test_parse_success_matches_both_backends`                                                                                                                                                                                                                                                                                          |
| 8.8     | Native boundary tests                                                                 | 8.8.1–8.8.4               | Pass    | `tests/test_spec_conformance.py::test_native_boundary_errors_are_not_silent`                                                                                                                                                                                                                                                                                        |
| 8.8     | Python boundary tests                                                                 | 8.8.1–8.8.4               | Pass    | `tests/test_spec_conformance.py::test_python_boundary_errors_are_not_silent`                                                                                                                                                                                                                                                                                        |
| 8.8     | Parity that both raise                                                                | 8.8.1–8.8.4               | Pass    | Both parametrized boundary tests in `tests/test_spec_conformance.py`                                                                                                                                                                                                                                                                                                |
| 8.9     | Native non-exhaustive test                                                            | 8.9.2                     | Pass    | `tests/test_spec_conformance.py::test_native_non_exhaustive_known_match_is_compile_error`                                                                                                                                                                                                                                                                           |
| 8.9     | Python non-exhaustive test                                                            | 8.9.3                     | Pass    | `tests/test_spec_conformance.py::test_python_non_exhaustive_known_match_warns_and_raises`                                                                                                                                                                                                                                                                           |
| 9       | CLI exists                                                                            | Acceptance criterion      | Pass    | `api/cli.py`                                                                                                                                                                                                                                                                                                                                                        |
| 9       | Quick Start validated                                                                 | 9.5                       | Pass    | —                                                                                                                                                                                                                                                                                                                                                                   |
| 9       | Examples directory exists                                                             | Acceptance criterion      | Pass    | —                                                                                                                                                                                                                                                                                                                                                                   |
| 9       | Test status matches Section 12                                                        | Acceptance criterion      | Pass    | README and 12.1 both record the current test baseline                                                                                                                                                                                                                                                                                                               |
| 9       | Package installs via pip metadata and build artifacts                                 | F1.1                      | Pass    | `pyproject.toml` declares package metadata and console script; `python -m build` produces wheel and sdist                                                                                                                                                                                                                                                           |
| 9       | `polyglot run` executes a file                                                        | F1.2                      | Pass    | `tests/test_f1_cli.py::test_run_hello_exits_zero_and_prints_five`                                                                                                                                                                                                                                                                                                   |
| 9       | `polyglot build` produces an extension                                                | F1.3                      | Pass    | `tests/test_f1_cli.py::test_build_hello_produces_extension` (skipped if cargo unavailable)                                                                                                                                                                                                                                                                          |
| 9       | `polyglot check` reports termination failures                                         | F1.4                      | Pass    | `tests/test_f1_cli.py::test_check_terminates_example_exits_zero`, `::test_check_non_terminating_reports_error`                                                                                                                                                                                                                                                      |
| 9       | Quick Start runs in under 10 minutes                                                  | F1.5                      | Pass    | README Quick Start uses `pip install`, a short `hello.poly`, and `polyglot run`; validated by CLI tests and examples                                                                                                                                                                                                                                                |
| 9       | `examples/` contains seven runnable files                                             | F1.6                      | Pass    | `tests/test_f1_cli.py::test_examples_directory_contains_seven_runnable_files`                                                                                                                                                                                                                                                                                       |
| M6      | `include!` splices items and runs in both backends                                    | 9.2, 10.23                | Pass    | `tests/test_m6_include.py::test_include_add_both_backends`, `::test_include_add_native_backend`                                                                                                                                                                                                                                                                     |
| M6      | Nested and relative-path includes resolve correctly                                   | 9.2                       | Pass    | `tests/test_m6_include.py::test_nested_include`, `::test_include_path_relative_to_including_file`                                                                                                                                                                                                                                                                   |
| M6      | Cyclic/missing includes rejected with five-line diagnostics                           | 9.2, 10.23                | Pass    | `tests/test_m6_include.py::test_cyclic_include_rejected`, `::test_missing_include_file`                                                                                                                                                                                                                                                                             |
| M6      | Duplicate, `..`, absolute, include-only, block, and non-string includes               | 9.2                       | Pass    | `tests/test_m6_include.py::test_duplicate_include_is_allowed_and_splices_twice`, `::test_include_with_parent_directory_segments_is_allowed`, `::test_include_with_absolute_path_outside_repo_is_allowed`, `::test_include_only_file_produces_empty_program`, `::test_include_inside_block_is_parse_error`, `::test_include_with_non_string_argument_is_parse_error` |
| M6      | Bundled `std:` namespace resolves, dedups, and ships                                  | 9.2.1–9.2.3, 10.35        | Pass    | `tests/test_std_include.py` covers resolution, traversal, cycles, and dedup; `tests/test_stdlib.py` covers every module on both backends, packaging, `E006`, and `NdArray` dedup                                                                                                                                                                                    |
| M7      | Stable error codes and span-aware diagnostics                                         | 2.4.7, 9.3, 10.24         | Pass    | `tests/test_m7_diagnostics.py` covers E001–E009 span formatting, E007 native rejection, E008 literal span, E005 multi-file chain, E006 resolved path, and JSON diagnostics for E001/E002/E005                                                                                                                                                                       |
| M7/LSP  | Recovered multi-diagnostics and UTF-16 positions                                      | 9.22, 10.40               | Pass    | `tests/test_lsp.py` covers multiple recovered syntax diagnostics and non-BMP position conversion in both directions                                                                                                                                                                                                                                                 |
| 8.23    | Shared unreachable-after-return warning                                               | 9.23, 8.23.9              | Pass    | `tests/test_flow_diagnostics.py` covers the message and source position                                                                                                                                                                                                                                                                                             |
| M4      | Additional integer types, `as` casts, and E001 boundaries                             | 2.5, 8.1, 10.26           | Pass    | `tests/test_m4_integers.py` covers the full Python/native integer matrix, literal and variable casts, E001 boundaries, `i128`/`u128` above 2^64, float/char/bool casts                                                                                                                                                                                              |
| M3      | HashMap API completion, BTreeMap, HashSet, nested values, and `get_mut` semantics     | 7.2.6–7.2.8, 10.25, 10.27 | Pass    | `tests/test_m3_collections.py` covers Python and native `BTreeMap`, `HashSet`, entry methods, nested HashMap depth-1 values, sorted/unspecified iteration, and `get_mut` copy semantics                                                                                                                                                                             |

### 12.3 Outstanding items that block a v0.4.0 conformance claim

No item blocks a v0.4.0 conformance claim, provided that:

- Every Partial in 12.2 is explicitly accepted as a known gap in this version.
- The 3 Partial criteria are listed in 12.3.1 with a justification for why each does not block conformance.

### 12.3.1 Accepted Partial items for v0.4.0

| Partial item                                        | Justification                                                                                                                  |
| --------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------ |
| 3.4 mutability preservation test                    | Behaviour exists; only the test name is missing from NOTES                                                                     |
| 6.4.1 Python async synchronous execution            | Behaviour is backend-specific per 11.3.1; not a parity gap                                                                     |
| 8.10.2 native `HashMap::get_mut` boundary reference | The by-value native map cannot safely return a mutable reference; the documented platform behaviour returns a copy. See 10.20. |

Each item above is either (a) covered by a Deferred clause, (b) a test-recording gap rather than a behaviour gap, or (c) explicitly assigned to next milestone in the roadmap.

## 13. Production JIT, WASM, and hard-frame requirements

**Status: the WASM backend ships the compute subset and its compile-time
aggregates.** It supports `i64`/`bool`, `String` values (13.2.8), printing
host imports (13.2.10), compile-time struct literals, vectors, enum variants
and bounded generic methods (13.2.7), and the linear-memory/ABI helper frame
in `backends.wasm.framework` covering the 13.2.2 layout helpers and 13.2.3
marshal/unmarshal helpers. Those paths are pinned by
`tests/test_wasm_backend.py` and `tests/test_wasm_framework.py`. A dynamic
aggregate at a function boundary (a struct/tuple parameter or return value)
remains outside the backend and is reported as structured `E003`, as 13.2.7
states; there is no WASI import, no async execution and no DWARF. The clauses
below describe the implemented requirements; any clause that names a limit
states it explicitly.

This section records the requirements for the speculative JIT frame, the WASM
production frame, and the hard compiler/runtime frames that sit above the
1,000-function rollout. These are model-and-tooling contracts: they must remain
deterministic, structured-diagnostic, and safe on every host, even when the
privileged operation they model is available only on one platform.

### 13.1 Frame A — speculative JIT (`runtime.jit`)

- **13.1.1** `jit_compile_hot_trace` MUST count executions per trace key and
  compile only at the hotness threshold; redefining a key with a different
  shape MUST raise `E008` rather than serve stale code.
- **13.1.2** Native codegen and executable-memory allocation MUST be gated on
  an explicit caller opt-in and a supported host (macOS/arm64 `MAP_JIT`). All
  other hosts and callers MUST receive a fully functional _model_ trace so the
  state machine remains testable.
- **13.1.3** Guards MUST be type, non-null, and bounds checks evaluated
  against concrete values, returning a report on failure (not an exception).
  A failed guard MUST deoptimize via `jit_deoptimize_to_interpreter_frame`,
  preserving all live values, the stack, and the source span. Guard exhaustion
  MUST produce `E008`.
- **13.1.4** Executable blocks MUST be immutable once published (W^X after
  commit) and MUST NOT be reclaimed while an active frame pins them. Inline
  caches and call sites MUST be patched copy-on-write under a per-site lock,
  deferring patches that would mutate live code.
- **13.1.5** Redefinition and hotpatch events MUST advance a version and epoch,
  invalidate dependent traces, clear call sites, and reclaim or defer code
  blocks. A hotpatch target that does not match the trace key MUST raise
  `E008`. Every diagnostic in this frame MUST carry the trace span.

### 13.2 Frame B — WASM production frame (`backends.wasm.framework`)

- **13.2.1** `wasm_lower_ir_to_module` MUST lower source, AST, HIR, or validated
  MIR to valid WAT and (where `wasmtime` is installed) a `.wasm` binary.
  Unsupported source constructs MUST raise structured `E003` diagnostics with
  a source span; a missing runtime MUST raise `E007`.
- **13.2.2** Linear memory MUST respect the `wasm32` 4 GiB ceiling (checked
  limit `2**32` by default). Field layout MUST be aligned, bump-allocated, and
  bounds-checked against a 16-byte-aligned shadow stack before any access.
- **13.2.3** The ABI MUST round-trip structs, tagged `Result`, strings, and
  slices deterministically; malformed shapes, out-of-range integers, and
  truncated payloads MUST raise structured diagnostics (`E001`/`E008`).
- **13.2.4** Host imports MUST be explicitly declared and implemented; export
  signatures MUST match the module's declared signatures. Signature drift or
  an unknown delegation target MUST raise `E001`. No ambient filesystem,
  clock, or process capability may be imported.
- **13.2.5** Trap/OOM paths MUST be reported as structured results (or `E008`
  in strict mode) without corrupting memory. Each isolated instance MUST use a
  fresh `Engine`/`Store`/`Memory` so no state leaks between runs; compiled
  modules may be cached only under a caller-supplied temp root.
- **13.2.6** `wasm_verify_dual_backend_parity` MUST compare normalized
  Python/Rust-PyO3/WASM outcomes and record WASM-unsupported constructs as
  explicit boundary skips, not false mismatches.
- **13.2.7** Before WAT emission, `wasm_preflight_validate` MUST reuse the
  shared frontend error types so the normalized `E001`–`E008` codes and messages
  are identical to the Python and native backends. `lower_wasm_aggregates` MUST
  monomorphize generics and specialize compile-time struct literals, vectors,
  enum variants, and bounded generic methods into scalar `i64`/`bool`
  expressions. Scalar locals MUST remain real WASM locals so mutation and
  loop-carried values are preserved. An aggregate function parameter, return
  value, or other dynamic aggregate ABI MUST raise structured `E003` with the
  source position instead of producing an invalid module. `String` is the one
  dynamic value the ABI carries, and it is an `i32` pointer, not an aggregate.
- **13.2.8** A `String` value MUST be an `i32` pointer to `[i32 len][utf-8
bytes]`, `len` MUST be the UTF-8 byte length, `+` MUST copy both sides into a
  fresh allocation, and `==`/`!=` MUST compare length then bytes. Literal offsets
  MUST live in the data segment at offset 8 or above and MUST be emitted before
  the heap is placed; the heap MUST start after the data segment, 8-byte aligned,
  so a literal and a heap block can never share bytes.
- **13.2.9** The module MUST export `memory`, `polyglot_alloc`, `polyglot_free`
  and `polyglot_reset`. `polyglot_alloc` MUST be first-fit over 16-byte
  `[block_size][next_free]` headers with 8-byte alignment, MUST reuse a freed
  block whose size covers the request, and MUST grow memory by whole 64 KiB pages
  (trapping on `memory.grow` failure). `polyglot_free` MUST return the block to
  the free list. `polyglot_reset` MUST restore the heap and free list to the base
  after the data segment, reclaiming every block at once.
- **13.2.10** The only permitted imports MUST be the four `env` printing
  functions `__poly_print_i64(i64)`, `__poly_print_bool(i32)`,
  `__poly_print_str(ptr i32, len i32)` and `__poly_print_newline()`.
  `print`/`println` MUST lower by argument type and MUST NOT copy the string into
  the host beyond the length the host reads. Any request for file, socket,
  process, clock or random access — `fs::`, `io::`, `net::`, `env::`,
  `process::`, `thread::`, `time::` paths, and the `input`/`read`/`write`/
  `eprint`/`panic`/`rand`/`now` builtins — MUST raise `E013`
  (`WasmUnavailableError`), whose message names the construct and carries the
  source span. `E013` MUST NOT be used for supported constructs.
- **13.2.11** Every top-level function MUST be exported under its Polyglot name,
  and a zero-argument `main` MUST additionally be reachable as `polyglot_run`
  with `main`'s result type. `polyglot build --backend wasm` MUST write the
  `.wat`; `--emit-wasm` MUST also write a binary that starts with the
  `\0asm` magic; `--emit-source-map` MUST write a JSON sidecar mapping each
  function to its source line and column. Optimisation level MUST be one of
  `speed`, `size`, `none` and MUST NOT change observable behaviour.
- **13.2.12** There is no WASI import, no WASI preview 2 runtime and no async
  execution: the module is a compute island. Debugging is the source-map
  sidecar; DWARF is not emitted. A host SHOULD create one instance per task and
  rely on `polyglot_reset` rather than sharing state across tasks.

### 13.3 Frame C — hard compiler/runtime frames

- **13.3.1** Mutually recursive generic expansion MUST unify aliases, detect
  cycles, and enforce a bounded specialization budget; exceeding the budget
  MUST raise `E002` and undefined references `E005`, never `RecursionError`.
- **13.3.2** Trait analysis MUST reject overlapping implementations (`E001`),
  missing associated types and unsatisfied higher-rank bounds (`E002`).
- **13.3.3** CFG verification MUST compute dominance sets, identify natural
  loop headers, and reject back edges whose header does not dominate the source
  (`E005`). Move analysis MUST be branch-aware and join states MUST agree.
- **13.3.4** RAII cleanup MUST schedule drops on all paths and reject a leak on
  an early-return or unwind path with `E002`.
- **13.3.5** Hotpatch concurrency models MUST reject reclamation while readers
  are active, descriptor loss during migration, raw-address TOCTOU (address or
  version drift), and failed verification MUST roll back atomically; all
  failures are `E008`.
- **13.3.6** Differential parity MUST be seed-reproducible, use isolated
  per-backend cache scopes and temp paths, normalize codes/failure modes rather
  than exception identities, and persist seed + source + normalized outcomes
  only on a genuine divergence.
- **13.3.7** The release gate MUST include a `hard-frames-parity` stage between
  `pytest-core` and `diff-fuzz`. It MUST run the JIT/WASM/hard-frame suites and
  the three-way parity seeds `1`, `42`, `9999`, and `2026`; each seed result is
  an independently reported check, and any mismatch or harness error blocks the
  gate. The per-seed runner MUST be injectable so unit tests never compile
  native code.
- **13.3.8** The release gate MUST include a `research-frames` stage between
  `hard-frames-parity` and `diff-fuzz`. It MUST run the H–K focused suites and
  an adversarial spec-oracle check as separately reported checks; any failed
  or missing check blocks the gate. The oracle runner MUST be injectable so
  verification tests never spawn native, JIT, or WASM code, and the gate MUST
  report that a passing oracle is bounded rather than a complete proof.

### 13.4 Platform and security caveats

- **13.4.1** `MAP_JIT` and the per-thread write-protect toggle are Apple
  Silicon/macOS specific; other hosts run model mode only. PEP 667 frame
  semantics and raw-address TOCTOU are modelled, not exercised against a live
  interpreter frame by default.
- **13.4.2** Native execution and host-import bridges are privileged paths:
  they require `trusted=True` and explicit opt-in. They are never enabled by
  untrusted input handling.

## 14. Ergonomic surface (Round 1)

This section records the five ergonomic features landed as Round 1. Each one
is a spelling that removes a hand-written boilerplate step without weakening a
existing guarantee: every construct below still obeys Sections 2–8, and where a
backend cannot lower a construct it refuses it by name with E003 instead of
silently producing a different value (Section 1.7).

The error codes used here are E014 (guard / optional-chain misuse), E015
(callable argument, trailing block, method reference), E016 (`with` and
extension conflicts) and E017 (units of measure). E014–E017 are reserved for
this section and are not used by any earlier milestone.

### 14.1 `guard`

`guard` is a statement that leaves the enclosing scope when a condition or a
pattern fails, so the code after it may use the checked value without another
branch:

```poly
fn first(xs: Vec<i64>) -> i64 {
    guard let v = xs.first() else { return -1 };
    v
}

fn clamp(n: i64) -> i64 {
    guard n > 0 else { return 0 };
    n
}
```

`guard let PAT = EXPR else BLOCK` binds `PAT` for the rest of the scope and
`guard COND else BLOCK` tests `COND` in place. `BLOCK` must diverge: its last
step (or any step) is `return`, `break`, `continue`, `raise` or a diverging
macro (`panic!`, `unreachable!`, `todo!`, `assert`, `assert_eq`, `assert_ne`,
`exit`). A block that falls through is E014, because the code after the guard
would otherwise read an unchecked value.

`guard` is a soft keyword: a function, field or binding may still be named
`guard`.

### 14.2 Optional chaining `?.` and `?[`

`base?.field` and `base?[index]` step through an `Option` and answer
`Option::None` as soon as a step is absent:

```poly
fn depth(w: Option<Outer>) -> Option<i64> {
    w?.inner?.x
}

fn head(xs: Option<Vec<i64>>) -> Option<i64> {
    xs?[0]
}
```

The subject must be an `Option`; a non-`Option` subject is E014. A chain may
contain any number of field, call and index steps in one expression, and an
index step past the end of a sequence answers `Option::None` rather than
panicking.

A call step runs a method on the value the chain has reached so far, so a
`None` subject skips the call instead of asking the `Option` to be callable:

```poly
fn twice(w: Option<Outer>) -> Option<i64> {
    w?.scale(2)
}

fn head(w: Option<Bag>) -> Option<i64> {
    w?.first()
}
```

A method that answers `Option` is unwrapped like an `Option`-valued field, so
`w?.first()` answers `Option<i64>`, not `Option<Option<i64>>`, and a `None`
result short-circuits the remaining steps. A member name that does not exist on
the value is E003 rather than `Option::None`: an absent optional step and a
misspelled method are different defects. The same rule covers fields: when the
checker knows the struct a value has, a field step and a plain `.` are both
resolved against that struct's declaration, so `p.missing` and `p?.missing` are
E003 at check time instead of an `AttributeError` at run time or a `None` that
hides the typo. A plain `.` after a `?.` step applies
to the `Option` the chain produced, so `w?.inner.x` is not a way to continue
past a hop — write `w?.inner?.x`. That `.` may only name a member of the
`Option` itself (`is_some`, `is_none`, `unwrap`, `unwrap_or`, `map`, `and_then`,
`filter`, `take`, `ok_or`, …); `w?.inner.len()` is E003 that says so, because
`len` belongs to the payload and the hop has to be written out.

### 14.3 Trailing blocks

A block written directly after a call is passed as the last argument:

```poly
let doubled = xs.map { |x| x * 2 };
let kept = xs.filter { |x| x > 1 };
```

The block is a closure, so it is exactly equivalent to writing the closure
inside the parentheses: `xs.map(|x| x * 2)` and `xs.map { |x| x * 2 }` produce
the same AST after parsing. A trailing block on a call whose last parameter is
not callable is E015. A trailing block is not allowed where `{` would start a
struct literal or a block body; the parser keeps the existing disambiguation
rules and only appends the block when a call is already complete.

### 14.4 Enumerable methods

Seven sequence methods read the way a person describes the grouping they want,
instead of hand-rolling an index loop. `sort` stays as it was: an in-place
mutation, so the copy spelling is the existing `to_sorted`:

| Method | Result |
| --- | --- |
| `drop_while(f)` | the suffix from the first element `f` rejects |
| `each_cons(n)` | overlapping windows of `n` elements |
| `each_slice(n)` | non-overlapping groups of `n` elements (last may be short) |
| `chunk_while(f)` | groups split where `f(previous, current)` is false |
| `group_by(f)` | a map from `f`'s answer to the elements that produced it |
| `tally` | a map from each element to how often it occurs |
| `interleave(other)` | alternating elements, the longer input finishing the tail |

`each_cons` and `each_slice` with a size `<= 0` are E015, since no window can
be formed. All seven return fresh values and leave the receiver unchanged.
The Python lane lowers each one to a runtime helper; the native lane refuses
them by name (E007) in Round 1 and the gap is recorded in
`docs/backend-matrix.md`.

### 14.5 Method references `&.method`

`&.method` is shorthand for "call this method on the element":

```poly
let lengths = ss.map(&.len);
```

It lowers to a one-parameter closure whose body is a method call on that
parameter, so it participates in every existing closure rule (capture, borrow,
callability) without a new node reaching either backend. Native lowering also
treats it as a method call; it is never reinterpreted as a field read.

### 14.6 Record update `with` and extension methods

`base with { field: value, ... }` builds a new value from `base` with the named
fields replaced:

```poly
let q = p with { x: 9 };
```

Every name must be a field of the base type; an unknown name is E016. A base
that is not a struct this program declares — a scalar, a collection, an
`Option<T>` or a host type — has no fields to replace and is E016 naming the
type it found. A base whose type the front end never learned is left to the
run-time helper rather than refused on a guess. `with` copies when the base
type is `Copy` and otherwise moves `base`, matching the ownership rules of
Section 3.
Naming `with` is still allowed for fields and bindings because it is a soft
keyword.

`#[extend] impl T { ... }` adds methods to a type from a later block. The
attribute is accepted on an `impl` block and lowers like any other `impl`, so
`p.method()` resolves the same way whether the method lives in the original
`impl` or in an extension. The target is the type, not only a struct: an enum
keeps the enum's name as the method's owner (`Pl_Colour_name`, not the variant's
path), and a scalar is filed under its spelling (`Pl_i64_double`) and takes
`self` as that scalar. Two extension blocks that declare the same method
for the same type are E016.

### 14.7 Units of measure

A unit is declared once and then used as a type argument:

```poly
unit s;
unit ms = 0.001_s;

fn speed(d: f64<m>, t: f64<s>) -> f64<m/s> { d / t }

let d: f64<m> = 100.0_m;
```

`unit NAME;` declares a base unit; `unit NAME = SCALE_base;` declares a scaled
one (`0.001_s`, or `0.001 s`). `f64<m>`, `i64<ms>`, `f64<m/s>` and
`f64<km*h>` are unit types: the unit is a dimension vector plus a scale.

A decimal literal may carry a unit suffix in the `1.0_m` form: the suffix must
follow the literal without a space, so `10_000` keeps its digit separator and
`10 _ms` stays two tokens.

The checker is deliberately conservative: it fires only when both operands
carry a known unit, and only for `+`, `-`, `%`, comparison, `as`, assignment
and `return`. A mismatch is E017, an unknown base unit is E017, a duplicate
declaration is E017 and a declaration cycle is E017. A scale difference
(`m` against `km`) is also E017 in Round 1: there is no implicit rescaling,
because a silent conversion would hide the arithmetic the caller asked for.
An explicit `as` between the same dimension folds the scale factor, so
`250.0_cm as f64<m>` is `2.5`; a value without a cast keeps the unit it is
written in, so `let x: f64<cm> = 250.0_cm` prints `250.0`.
Multiplication and division form dimensions (`m / s` is `m/s`) and do not
require equal inputs.

Code generation erases the unit from the type, so every backend sees a plain
`f64` or `i64`. A suffixed literal and an explicit `as` may still carry the
scale into the runtime value; the type is gone, the magnitude the program
asked for is not.

### 14.8 Did-you-mean hints

An unknown field, variant or name reports the closest declared name:

```
error[E003]: struct pattern Row has unknown fields: lenght
  help: did you mean `length`?
```

The engine is a banded Levenshtein distance with an early exit. The allowed
distance grows with the input (`1` for names up to three characters, `2` up to
six, `3` beyond), at most three candidates are shown, and the order is total
(distance, then length difference, then the name) so the same program prints
the same hint on every run and on every backend. Case-only differences are
compared folded, so `lenght` against `Length` still matches. A bare
identifier with no binder and a type annotation within two edits of a builtin
or declared type are diagnosed at `check`; an arbitrary external type is left
to the lane, because this lane erases unknown annotations. Hinting adds a
`help:` line to an existing code; it never introduces a new error code.

### 14.9 Backend coverage in Round 1

| Feature | Python lane | Native (Rust) lane | c99 / zig / wasm / jit |
| --- | --- | --- | --- |
| `guard` | yes | yes (`let ... else`) | E003 by name |
| `?.` field / call / index steps | yes (an `Option`-returning method is unwrapped) | field and call steps yes, index steps E007; an `Option`-valued hop is not unwrapped | E003 by name |
| trailing blocks | yes | yes (closure argument) | E003 by name |
| the seven new Enumerable methods | yes | E007 by name | E003 by name |
| `&.method` | yes | yes (method call) | E003 by name |
| `with` | yes | yes (copy-and-assign) | E003 by name |
| `#[extend]` | yes | yes (same as `impl`) | E003 by name |
| `unit` / `f64<u>` | checked, then erased | checked, then erased | checked, then erased |
| did-you-mean | yes | yes (shared engine) | shared engine |

Every refusal in the third column is a code, not prose: the c99, wasm and jit
lanes raise their own refusal classes carrying E003 ("translation error —
unsupported construct") and the CLI prints it, while the one host limit
("the JIT backend requires macOS on Apple Silicon") intentionally carries no
code because no source is at fault. The zig lane is the exception: the Round-1
collection methods are *not* refused by name there — a small literal lowers to
an anonymous struct, the call is emitted verbatim and `zig build-lib` fails
with its own message. That gap is recorded open as `zig-lane-refuses-late`,
and the `zig` cell in `docs/backend-matrix.md` stays open rather than claiming
the row.

### 14.10 Function defaults and named arguments

A trailing parameter may declare a literal default:

```poly
fn between(low: i64, high: i64 = 10, step: i64 = 1) -> i64 {
    low + high + step
}
```

The default must be a literal or a signed literal, so it is folded without
name resolution, and every parameter after one with a default must declare its
own. A call may omit trailing defaults, and it may name arguments:

```poly
between(1)
between(step = 5, low = 1)
```

A positional argument cannot follow a named one, a parameter cannot be given
both positionally and by name, and an unknown or missing name is a translation
error. The front end puts every call back in parameter order before lowering,
so the Python and Rust lanes receive one calling convention and a method
default is filled by the same rule. A default on a method excludes the
receiver, exactly as a call does.

Two free functions with the same name are a parse error: overloading by
parameter type is deliberately not part of this call model. A backend that does
not implement the expansion refuses the declaration rather than emitting a
short call.

## 15. Computation expressions (Round 2-1)

A scope removes the `match` ladder a chain of fallible steps would otherwise
need. It is **syntax**: the parser rewrites it into an ordinary `match` before
any backend sees the tree, so no backend implements this section and no
backend can disagree about it. The two carriers shipped here are `result` and
`option`; a user-defined builder is deferred (Section 15.5).

### 15.1 Scope form

```
fn pair(a: i64, b: i64) -> Result<i64, String> {
    result {
        let! x = one(a);
        let! y = one(b);
        return x + y;
    }
}
```

A scope is `result { .. }` or `option { .. }` in expression position. The braces
hold statements, ending in a value or a `return`. A scope is an expression, so
it may be bound (`let p = result { .. };`), returned, or passed as an argument.

A struct literal whose name happens to be `result` is still a struct literal:
the body decides. A body that starts with a field (`name:`, `name,`, `name`,
`..rest` or `}`) is a literal; anything else is a scope (Section 15.2 makes the
distinction load-bearing because the other reading was a silent misparse).

### 15.2 Bindings and the value

- `let! PAT = EXPR` binds the payload of the successful case (`Ok` for
  `result`, `Some` for `option`) and carries the rest of the scope as the
  continuation. `EXPR` must be present.
- Plain statements (including plain `let`) are allowed between bindings and run
  in source order, inside the continuation of the binding above them.
- The scope ends in a value expression, or in `return VALUE`. Both are wrapped:
  `Ok(VALUE)` / `Some(VALUE)`. A value already written as `Ok(..)`, `Some(..)`
  or `None` is not wrapped a second time.
- `return! EXPR` yields `EXPR` itself without wrapping, which is the spelling for
  passing an already-carried value through (`return! inner`).
- `return`/`return!` may only be the **last** statement of a scope. They mean the
  scope's value, never the enclosing function's return.
- In `result`, the failure path re-emits the same `Err` payload. In `option`,
  the failure path is `None`.
- Scopes nest; the inner one closes at its own closing brace.

### 15.3 What is refused

| Construct | Result |
| --- | --- |
| `let!` outside a scope | E003, "`let!` is only valid inside a `result` or `option` scope" |
| `return!` outside a scope | E003, same shape for `return!` |
| `?` inside a scope | E003, "`?` exits the enclosing function, not the scope; use `let!`" |
| `return` not last in a scope | E003, "must be its last statement" |
| `return` with no value in a scope | E003, "`return` inside a scope needs a value" |
| a scope ending in `Err(..)` | E003, "cannot end in `Err`; use `return!`" |
| a scope with no value and no `return` | E003, "must end with a value or `return`" |

All of these are parse-time, so the diagnostic carries the line and column of
the offending token rather than of the rewritten `match`.

### 15.4 Desugaring

```
result { let! x = e1; let! y = e2; return t }
```

becomes

```
match e1 {
    Ok(x) => match e2 {
        Ok(y) => Ok(t),
        Err(__scope_err) => Err(__scope_err),
    },
    Err(__scope_err) => Err(__scope_err),
}
```

`option` substitutes `Some`/`None`. Plain statements between bindings become a
block wrapping the continuation, so `let! a = ..; log(a); let! b = ..; v` reads
`Ok(a) => { log(a); <continuation> }`.

### 15.5 Deferred: user-defined builders

The F# shape with a builder type (`bind`/`wrap` resolved from a user value) is
**not** in this section. It would lower to generic associated methods on both
lanes, and the native lane could not be verified on the authoring host (no
cargo), so shipping it would put an unverified lowering behind a new syntax.
The two carriers above cover the error-propagation case the feature exists for;
a builder form is Round 3 material.

### 15.6 Backend coverage

| Lane | Support |
| --- | --- |
| Python | yes, tested end to end (values, both failure positions, nesting) |
| Native (Rust) | same tree; the generated text is a nested `match`. Verified as text, not by `rustc` on the authoring host (no cargo) |
| c99 / zig / wasm / jit | no new node is introduced; a lane that lowers `match` over `Result`/`Option` already carries this section. Not exercised for Round 2-1 |
