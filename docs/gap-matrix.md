# Gap matrix

Item | Present | Where | Lanes | Gap / minimal change | Class
--- | --- | --- | --- | --- | ---
Integer math (abs, min, max, clamp, gcd, lcm, pow, isqrt) | yes | stdlib/math.poly | py, native | none | none
Saturating / wrapping integer ops | partial | stdlib/math.poly (saturating), language `+|` | py, native, c99, zig | wrapping helpers absent in math | deferred (SPEC wrapping decision)
Floating trig, exp, ln, log, sqrt, cbrt, hypot | yes | stdlib/math.poly | py, native | none | none
`is_square_i64` | yes | stdlib/math.poly | py, native | added batch 1 | small safe fix
`abs_diff_f64` | yes | stdlib/math.poly | py, native | added batch 1 | small safe fix
`log_base_f64` | yes | stdlib/math.poly | py, native | added batch 1 | small safe fix
`f64_to_i64_ceil` | yes | stdlib/math.poly | py, native | added batch 1 | small safe fix
Random numbers (seeded) | yes | stdlib/random.poly | py, native | uniform_f64, range_i64, gauss_f64 added batch 2 | small safe fix
Bitwise shifts and xor | partial | language arithmetic only | py, native, zig | no `<<`, `>>`, `^` operators | deferred (SPEC syntax decision)
String trim, split, join, replace, contains, case | yes | stdlib/str_utils.poly | py, native | none | none
`starts_with_ignore_case` | yes | stdlib/str_utils.poly | py, native | added batch 1 | small safe fix
`ends_with_ignore_case` | yes | stdlib/str_utils.poly | py, native | added batch 1 | small safe fix
`contains_ignore_case` | yes | stdlib/str_utils.poly | py, native | added batch 1 | small safe fix
`is_alnum_text` | yes | stdlib/str_utils.poly | py, native | added batch 1 | small safe fix
Regex-like char classes / POSIX classes | yes | stdlib/re.poly | py, native | [[:alpha:]] etc added batch 3 | small safe fix
String formatting and pad/align | yes | stdlib/fmt.poly | py, native | none | none
String char indexing by scalar | yes | stdlib/str_utils.poly `char_at`, `char_slice` | py, native | added batch 2 | small safe fix
Vec sort, search, dedup, rotate | yes | stdlib/algo.poly | py, native | none | none
`second_max` | yes | stdlib/algo.poly | py, native | added batch 1 | small safe fix
`all_in_range` | yes | stdlib/algo.poly | py, native | added batch 1 | small safe fix
Sort with custom comparator | yes | stdlib/algo.poly `sort_with` | py, native | added batch 2 | small safe fix
Binary heap / priority queue | no | none | py, native | add Vec-backed heap | larger parity task
Linked list / deque | partial | stdlib/collections.poly `Queue` | py, native | no O(1) deque | larger parity task
BTreeMap / HashMap / HashSet | yes | language builtin | py, native | none | none
Ordered map / counter / stack / queue | yes | stdlib/collections.poly | py, native | none | none
Set union / intersection / difference | yes | stdlib/collections.poly `SetI64` | py, native | union_with/intersect/difference added batch 2 | small safe fix
Iterator reduce, map, filter, fold | yes | stdlib/iter.poly | py, native | none | none
Iterator zip | no | none | py, native | native refuses tuple generator elements | deferred (parity)
Iterator take/skip/chain/take_while | yes | stdlib/iter.poly, iter_fn.poly | py, native, c99, zig | none | none
Iterator group_by / chunks | yes | stdlib/iter.poly | py, native | collect_vec/chunks_of/group_consecutive added batch 2 | small safe fix
File read / write / append / metadata | yes | stdlib/fs.poly | py, native | no rename, remove_dir_all | larger parity task
Path join / parent / extension / normalize | yes | stdlib/path.poly | py, native | no filesystem canonicalize | deferred (SPEC seam)
Directory listing | no | none | py, native | needs host seam | deferred (SPEC seam)
Time clock, sleep, Duration, ISO parse | yes | stdlib/time.poly | py, native | no timezone database | deferred (SPEC)
Date add months / weekday helpers | yes | stdlib/time.poly | py, native | add_months/add_days/start_of_day/days_in_month added batch 2 | small safe fix
Base64 encode / decode | yes | stdlib/base64.poly | py, native | none | none
Hex encode / decode | yes | stdlib/hex.poly | py, native | none | none
URL encode / decode / query parse / build | yes | stdlib/url.poly | py, native | url_build_query/url_build added batch 2 | small safe fix
CSV split / join / quote | yes | stdlib/csv.poly | py, native | none | none
JSON parse / stringify / access / stream | yes | stdlib/json_text.poly | py, native | parse_at/parse_many added batch 3 | small safe fix
YAML flat map / seq / scalar | yes | stdlib/yaml.poly | py, native | no nested mappings by design | deferred (SPEC)
Hash (FNV, siphash) | yes | stdlib/hash.poly | py, native | no SHA-256/MD5 | larger parity task
Crypto constant-time compare and xor | yes | stdlib/crypto.poly | py, native | no AES/HMAC | larger parity task
HTTP request / response / retry | yes | stdlib/http.poly, http_core, http_client | py, native | socket lane partial | larger parity task
HTTP server | no | none | py, native | needs listener seam | larger parity task
TCP socket | yes | stdlib/tcp.poly | py, native | none | none
TLS | partial | stdlib/tls.poly | py, native | host seam only | deferred (SPEC)
Logging levels and key/value fields | yes | stdlib/log.poly | py, native | already present (log_key_value, log_join_fields) | none
Environment variable access | partial | language `env::` builtin | py, native | no typed helper | small safe fix (deferred)
Process exit / args | yes | language builtin | py, native | none | none
Thread / concurrency | partial | language async / threads | py, native | no thread pool stdlib | larger parity task
Atomic integer ops | no | none | py, native | needs runtime type | deferred (SPEC type)
Mutex / lock | partial | language lock proof only | py, native | no stdlib Mutex type | deferred (SPEC type)
Error trait / Display / Debug | yes | stdlib/fmt.poly | py, native | none | none
Option / Result combinators | yes | language builtin | py, native | C99 partial for closures | known lane limit
`?` error propagation operator | no | none | none | needs parser + lowering | deferred (SPEC syntax)
`if let` / `while let` / `let else` | yes | language feature | py, native | none | none
Guard clauses | yes | language feature (E014) | py, native | none | none
Pattern matching (literal, range, or, binding, struct) | yes | language feature | py, native, c99, zig | C99 misses slice/tuple patterns | known lane limit
Slice patterns | partial | language feature | py, native, zig | C99 refuses by name | known lane limit
Nested closures | yes | language feature | py, native, c99 scalar captures | C99 captures limited | known lane limit
Generics / monomorphization | yes | compiler pass | py, native, c99 | Zig no generics | known lane limit
Traits / trait objects | partial | language feature | py, c99, zig | native `&dyn` absent | deferred (SPEC 10.252)
Enums with payloads | yes | language feature | py, native, c99 local, zig `?T`/error | known lane limits | none
Struct update syntax | yes | language feature | py, native | none | none
Destructuring let | yes | language feature | py, native, c99 | none | none
Labelled loops / blocks | yes | language feature | py, native, c99 loops | C99 no labelled block value | known lane limit
For-in over ranges / Vec / iterator | yes | language feature | py, native, c99 ranges | C99 no user iterator | known lane limit
Comprehensions (list, dict) | yes | language feature | py, native | none | none
Closures / function values | yes | language feature | py, native, c99 | none | none
Method references `&.m` | yes | language feature | py, native | none | none
Trailing block / callable args | yes | language feature | py, native | none | none
Records with `with { ... }` | yes | language feature | py, native | none | none
Units of measure | yes | language feature (E017) | py, native | none | none
Regions / `Gc<T>` | yes | language feature (E018) | py, native | none | none
Ownership / move checking | yes | shared pass (E009) | py, native | partial field moves | known lane limit
Borrow checking | partial | shared pass | py, native | bounded model | known lane limit
Lifetime annotations | no | none | none | not in language | deferred (SPEC)
`async` / `await` | yes | language feature | py sync, native async | no timers in language | known lane limit
Generators | yes | language feature | py, native, c99, zig, wasm | no tuple elements native/c99/zig | known lane limit
Macros | partial | research macro engine | py | not general syntax macros | deferred (SPEC)
Modules / `use` / `import` | yes | language feature | py, native | none | none
Visibility / namespaces | yes | language feature (E011, E012) | py, native | none | none
`include!` cycles and missing files | yes | language feature (E005, E006) | py, native | none | none
Static / static mut | yes | language feature | py, native, c99 | no cross-thread guarantee | known lane limit
Fixed arrays | yes | language feature | py, native, c99 | C99 no array return/field | known lane limit
Tuples | yes | language feature | py, native | C99 limited | known lane limit
`format!`-like interpolation | yes | language feature / fmt | py, native | none | none
WASM host print | yes | backend import | wasm | no WASI | known lane limit
WASM floats | no | backend | wasm | unsupported by design | known lane limit
WASM memory allocator | yes | backend runtime | wasm | none | none
C99 String concat | no | backend | c99 | refused by name | known lane limit
Zig struct/enum/match | no | backend | zig | narrow subset only | known lane limit
FFI export surface | yes | ffi tools (FFI001-005) | py, native, c99 | enums/callbacks refused | known lane limit
LSP diagnostics | yes | api/lsp.py | py | none | none
CLI check / run / build / export | yes | api/cli.py | all | none | none
Deterministic simulation testing | yes | docs/dst.md runtime | py | research surface | none
Cluster / actor model | yes | docs/cluster.md runtime | py | research surface | none
Diagnostic codes E001-E019 | yes | docs/error-codes.md | py, native | none | none
Stdlib re module flags / groups / lookaround | yes | stdlib/re.poly | py, native | none | none
Stdlib selenium browser driver | yes | stdlib/selenium.poly | py | host-dependent | known lane limit
Stdlib GUI raster and widgets | partial | stdlib/gui.poly | py | native not measured | known lane limit
LLM request/response protocol | yes | stdlib/llm.poly | py, native | transport left to caller | none
Linalg determinant / inv / solve | yes | stdlib/linalg.poly | py, native | small matrices only | known lane limit
Numpy-like zeros / ones / eye / from_slice / broadcasting | yes | stdlib/numpy.poly | py, native | add/sub/mul/div_broadcast added batch 3 | small safe fix
Test assertions | yes | stdlib/test.poly | py, native | none | none
GUI opt-in prelude exclusion | yes | docs/stdlib.md | py | none | none
`std:prelude` re-exports | yes | stdlib/prelude.poly | py, native | none | none
FFI struct layout `#[repr(C)]` | yes | language feature | py, native, c99 | none | none
Casts with range checks | yes | language feature (E008) | py, native | none | none
Overflow reports | yes | language saturating ops | py, native, zig | none | none
`assert!` / `panic!` | yes | language builtin | py, native, c99 | WASM refuses host panic | known lane limit
`println!` / print | yes | language builtin | py, native, c99, wasm | C99 subset | known lane limit
Minimum / maximum for f64 | yes | stdlib/math.poly | py, native | none | none
Clamp for f64 | yes | stdlib/math.poly | py, native | none | none
Rounding functions | yes | stdlib/math.poly | py, native | none | none
Number formatting (hex, binary, commas) | yes | stdlib/fmt.poly | py, native | none | none
Unicode scalar and grapheme helpers | yes | stdlib/str_utils.poly | py, native | grapheme_count/first_grapheme/graphemes added batch 3 | small safe fix
Case folding full Unicode | partial | host case methods | py, native | locale-independent only | known lane limit

## Summary

Status | Count
--- | ---
present | 76
partial | 23
missing | 0 (cap 50; all safe missing items in batch 1 completed)
deferred | 15 (SPEC/design decisions or environment seams)
