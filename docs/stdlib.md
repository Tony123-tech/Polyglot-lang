# Bundled standard library

`include!("std:<name>");` adds a module from `stdlib/`. All modules are pure
`.poly` source and run on the Python and native backends. `std:prelude`
re-exports the common modules; `std:gui` stays opt-in.

| Module | Purpose |
| --- | --- |
| `math` | integer, float and number-theory helpers |
| `algo` | sorting, searching and sequence helpers |
| `str_utils` | string and Unicode-scalar helpers |
| `collections` | `Stack`, `Queue`, `SetI64`, `Counter`, `MapI64` |
| `io` | byte buffers, chunked file readers/writers and I/O boundary guards |
| `iter` | reductions and adapters for `Iterator<i64>` |
| `numpy`, `linalg` | matrix and linear-algebra helpers |
| `random` | deterministic and host-seeded numbers |
| `time` | clock, sleep and `Duration` |
| `fs` | file helpers |
| `path` | lexical path helpers |
| `fmt` | `Display` and `Debug` traits |
| `yaml` | flat YAML mappings and sequences of scalars |
| `llm` | chat-completion request/response protocol, transport left to the caller |
| `http` | HTTP request/response shape, status classes and retry policy |
| `http_urllib` | the reference lane's real transport for `http` |
| `http_socket` | HTTP/1.1 written out by hand over a bare TCP seam |
| `re` | regular expressions: parse a pattern (classes, anchors, lazy repeats, `i`/`m` flags), then match, search, scan, split and substitute |
| `selenium` | drive a real browser: navigate, look up elements by any `By` strategy, click, type, upload, select options, run scripts, wait, cookies, storage, alerts, frames, windows, action chains (chrome, firefox, edge) |
| `gui` | drawing and widgets (opt-in) |

## Recent additions

`math`: `min_f64`, `max_f64`, `clamp_f64`, `sign_i64`, `is_even`, `is_odd`,
`factorial`, `fibonacci`, `is_power_of_two`, `next_power_of_two`,
`log2_floor`, `abs_diff`, `div_floor`, `mod_floor`, `isqrt`.

`str_utils`: `char_count`, `is_ascii_text`, `is_digit_text`, `is_alpha_text`,
`find_char_index`, `rfind_char_index`, `truncate_chars`, `words`,
`count_words`, `pad_center`, `remove_prefix`, `starts_with_any`, `parse_i64`
(saturates at the i64 bounds instead of wrapping), `char_slice`.

`algo`: `merge_sorted`, `lower_bound`, `upper_bound`, `rotate_right`,
`take_values`, `drop_values`, `mean_f64`, `count_even`, `sum_squares`,
`partition`, `dedup_preserve`, `index_of_max`, `index_of_min`.

`collections`: `MapI64` keeps insertion order and offers `insert`, `get`,
`get_or`, `contains_key`, `remove`, `len`, `is_empty`, `keys`, `values` and
`to_pairs`. `Counter` has `add`, `add_many` (negative amounts subtract),
`remove`, `total`, `top_key`, `keys`, `values` and `merge`.
`map_from_pairs` and `counter_from_names` build the two types from input.

All five containers wrap a `Vec` and every lookup is a linear scan, so
`insert`, `get`, `contains` and `remove` are `O(n)`; `len`, `is_empty` and
`to_vec` are `O(1)`/`O(n)` copies. `Queue::dequeue` is `O(n)` because it shifts
the remaining elements rather than keeping a head index — fine for the short
queues this module is for, not for a long-lived work queue.

`dict_from_pairs` returns the built-in `HashMap`, not a type from this module.
The parser lowers `{k => v for … in …}` onto it, so it has to exist even though
`HashMap` is built in; `map_from_pairs` is the ordered, `Vec`-backed
counterpart for `MapI64`.

`SetI64` and `MapI64` carry the `I64` suffix because `Set` and `Map` are
already parser aliases for the built-in `HashSet` and `HashMap`; `Stack` and
`Queue` hold `i64` too but their names were free.

`re` (v0.5): the four zero-width assertions `(?=…)` `(?!…)` `(?<=…)` `(?<!…)`,
the word boundaries `\b` and `\B`, and `(?#…)` comments. A lookbehind must be
of fixed width, so `(?<=ab|cd)` is accepted and `(?<=a+)` is a `compile:`
error. Assertion bodies are compiled as separate programs that share the main
program's capture slots, which is why a group captured inside `(?=…)` is
visible afterwards. v0.4 patterns are unchanged.

`re` (v0.4): counted repetition `a{3}` `a{2,4}` `a{3,}` and its lazy form
`a{2,4}?`, and backreferences `\1`..`\9` and `(?P=name)`, which compare against
the text an earlier group captured in the same attempt. This release also fixes
group numbering: it used to be handed out when a group closed, so `(a(b))`
numbered the inner group first and `(a)(b)\2\1` read the wrong slots. v0.3
patterns are otherwise unchanged.

`re` (v0.3): named groups `(?P<name>…)` with `group_names`, `group_index` and
`group_by_name`; plain grouping `(?:…)`; the shorthand classes `\d \w \s` and
`\D \W \S`, alone, inside a class, or as the whole class; the `x` flag
`flag_ignore_whitespace` with `#` comments; `sub_n`, `split_keep` and
`split_keep_n`; `error_kind` and `is_valid_with`; `ReCache`; `trace`; and a
literal-prefix fast path so a scan skips start positions that cannot match. v0.2
patterns are unchanged.

`re` (v0.2): character classes `[abc]` `[a-z]` `[^0-9]`, anchors `^` `$`, lazy
repetition `a*?` `a+?` `a??`, and a flag word for case-insensitive and multiline
matching. `Regex` gained `find`, `find_iter`, `split_n`, `sub` with a count,
`pattern`, `flags` and `debug_dump`; `Match` gained `groups` and `describe`; the
module gained `escape`, `is_valid`, `compile_with`, `compile_with_flags` and the
`flag_*` constructors. The step budget is now per operation rather than per start
position, and an empty group no longer emits a jump. v0.1 patterns are unchanged.

## New helpers (batch 2027)

`math`: `min3_i64`, `max3_i64`, `clamp_min_i64`, `clamp_max_i64`,
`saturating_add_i64`, `saturating_sub_i64`, `saturating_mul_i64`,
`gcd3`, `lcm3`, `pow_i64`, `ceil_f64`, `floor_f64`, `round_f64`,
`trunc_f64`, `hypot_f64`, `is_negative`, `is_positive`, `sign_f64`,
`bit_count_i64`, `trailing_zeros_i64`, `leading_zeros_i64`, `log10_f64`,
`ln_f64`, `log2_f64`, `pow_f64`, `sin_f64`, `cos_f64`, `tan_f64`,
`min_f643`, `max_f643`, `cbrt_f64`, `is_finite_f64`, `i64_to_f64`,
`f64_to_i64`, `bool_to_i64`, `i64_to_bool`, `min4_i64`, `max4_i64`,
`square_i64`, `cube_i64`, `sum3_i64`, `avg_i64`, `median3_i64`,
`is_multiple`, `deg_to_rad`, `rad_to_deg`, `double_i64`, `triple_i64`,
`half_i64`, `abs_sum_i64`.

`str_utils`: `remove_suffix`, `ensure_prefix`, `ensure_suffix`,
`collapse_whitespace`, `trim_quotes`, `title_case`, `swap_case`,
`byte_count`, `split_lines`, `normalize_spaces`, `is_blank`,
`ensure_not_empty`, `reverse_words`, `to_snake_case`, `to_upper_snake`,
`count_char`, `has_upper`, `has_lower`, `has_digit_str`, `strip_prefix`,
`strip_suffix`, `split_at`, `repeat_char`, `is_whitespace_text`,
`partition_text`, `count_occurrences_str`.

`algo`: `range_vec`, `iota`, `fill_vec`, `concat_vecs`, `prefix_sum`,
`suffix_sum`, `unique_count`, `zip_product`, `windows_sum`, `chunk`,
`all_positive`, `all_negative`, `count_positive`, `count_negative`,
`running_min`, `running_sum`, `sort_descending`, `flatten_vecs`,
`frequencies`, `max_pair`, `min_pair`, `count_if_positive_prefix`.


## Gap-fill batch 3

`re`: POSIX classes `[[:alpha:]]`, `[[:digit:]]`, `[[:alnum:]]`, `[[:upper:]]`,
`[[:lower:]]`, `[[:xdigit:]]`, `[[:space:]]`, `[[:punct:]]`, `[[:word:]]`.
`json_text`: `parse_at` and `parse_many` for incremental and multi-value input.
`str_utils`: `grapheme_count`, `first_grapheme`, `graphemes`.
`numpy`: `NdArray::add_broadcast`, `sub_broadcast`, `mul_broadcast`,
`div_broadcast` (2-D size-1 axis broadcasting).

## Gap-fill batch 2

`str_utils`: `char_at`.
`algo`: `sort_with` (custom comparator).
`collections`: `SetI64::union_with`, `SetI64::intersect`, `SetI64::difference`.
`iter`: `collect_vec`, `chunks_of`, `group_consecutive`.
`url`: `url_build_query`, `url_build`.
`time`: `DateTime::add_months`, `DateTime::add_days`, `DateTime::start_of_day`,
public `days_in_month`.
`random`: public `Rng::uniform_f64`, `Rng::range_i64`, `Rng::gauss_f64`.

## Gap-fill batch 1

`math`: `is_square_i64`, `abs_diff_f64`, `log_base_f64`, `f64_to_i64_ceil`.
`str_utils`: `starts_with_ignore_case`, `ends_with_ignore_case`,
`contains_ignore_case`, `is_alnum_text`.
`algo`: `second_max`, `all_in_range`.

## `io`

`io` is the byte-buffer and chunked-stream module. It has no traits and no
path type; those are not part of this module. `read_to_string` and
`write_all` wrap the whole-file text seam. `Cursor` reads an in-memory
`Vec<u8>`: `read(size)` clamps at the end, a negative size reads the rest,
zero reads nothing, and `read_u8` reports `E004 UnexpectedEof` at the end.

`BufReader` and `BufWriter` stream through the chunked byte seam
`__fs_read_bytes` / `__fs_write_bytes`. `buf_size` must be at least 1; zero or
a negative value is refused with `E003 InvalidInput` by `new` and by `copy`.
`copy(src, dst, buf_size)` copies through them and returns the byte count.
`BufReader::read` uses the same size rules as `Cursor::read`; `BufWriter`
flushes full `buf_size` pieces while `write` runs and flushes the tail on
`flush`/`close`.

There are no placeholder functions in this module. The earlier
`empty_read`/`sink_write` stubs were removed rather than left pretending to do
I/O. The module is tested with the fault-injection seam in
`tests/test_fault_injection.py`.

## `yaml`

`yaml` reads the shape of YAML that config files use — a mapping, or a block
sequence of scalars, one entry per line — and returns canonical text.
`parse_map` gives `Vec<Entry>` in file order, `parse_seq` gives `Vec<String>`,
`lookup`/`has_key` answer for a key (last occurrence wins),
`sensitive_keys` names keys whose lowercased name contains `key`, `secret` or
`token` so a caller can warn before printing them, and
`stringify_entries`/`stringify_seq` write the canonical form back.
`parse_scalar` normalises one value: `+007` and `007` become `7`, `-0` becomes
`0`, `TRUE` becomes `true`, `~`/`null`/`NULL` become `null`, quoted strings are
unescaped (`\\`, `\"`, `\/`, `\n`, `\t`, `\r`; `''` for a quote in a
single-quoted scalar), and anything that is not all digits with an optional sign
stays a string — floats are not parsed.

It refuses rather than guesses, and names the line: indentation of any kind,
tab indentation, a key with no value (nested mappings), a sequence inside a
mapping, `{}`/`[]` flow collections, `&`/`*` anchors, `!!` tags, `|`/`>`
block scalars, `---`/`...` document markers, unknown escapes, and integers
outside `i64` (`-9223372036854775808` is accepted; `9223372036854775808` is
not). Comments are whole-line `#` only; there is no inline comment stripping,
so `a: b # c` keeps `# c` as part of the value.

## `llm`

`llm` is the request/response shape of an OpenAI-compatible chat endpoint, with
the transport left outside the language. Every function that performs IO takes

```poly
send: fn(String) -> Result<String, String>
```

which receives the request body and returns the response body — a caller with an
HTTP client passes a closure over it, a test passes a literal, a lane with no
network passes one that returns `Err`. The module opens no socket, reads no
environment variable and holds no key of its own.

`Message::system`/`user`/`assistant` build the roles; `LlmConfig::new` then
`with_key`, `with_temperature(milli)` (thousandths of a unit, so `1000` is `1.0`
and no float formatter can round `1.005` down) and `with_max_tokens` describe the
call. `build_chat_request` and `build_completion_request` render the body and
never fail; `parse_chat_response` is total — every input, including `""` and
`"{}"`, returns a value or an `LlmError`, never a half-filled response.

`LlmError` separates three failures a caller handles differently:
`Transport(String)` when `send` itself failed, `BadResponse(String)` when the
body arrived but did not parse or carried an error object, and `BadRequest(String)`
when the request was refused before `send` was called — an empty message list, for
instance, so a caller cannot spend a request the endpoint would reject.
`LlmResponse::truncated()` reports `finish_reason` of `length`, so a reply cut off
at the token limit is not read as complete.

`chat_over_http` and `complete_over_http` are the same calls one level up: the
transport speaks `HttpRequest`/`HttpResponse`, so the endpoint, the bearer token
and the content type come from `LlmConfig`, and `chat_request` is available on
its own for a caller that wants to log or rewrite the request before sending it.
A non-2xx status is a `LlmError::BadResponse` naming the status; a url `std:http`
refuses is a `LlmError::BadRequest`.

Lane status: this module runs on the reference (Python) lane today. The Zig lane
has no lowering for `text.chars()` and fails to compile it — recorded as `zig-1`
in `docs/skipped-items.md`. Because the transport is a parameter and not a seam,
nothing in this module assumes a network: the gap above is the only thing between
`llm` and the Zig lane.

## `http`

`http` is the request you build and the response you classify, plus the error
contract between them. Like `llm`, it opens no socket: every IO entry point takes

```poly
transport: fn(HttpRequest) -> Result<HttpResponse, HttpError>
```

so a caller with a real client passes a closure over it, a test passes a literal
response, and a lane with no network passes one that returns
`HttpError::UnsupportedBackend`. Nothing here knows which it got.

`get`/`post`/`put`/`delete` and `request(method, url)` build a request with a
30-second timeout and a `user-agent`; `with_header` appends,
`set_header` replaces, `with_json_body` sets the body and the content type,
`with_bearer` sets `Authorization`. Header lookup (`request_header`, `header`) is
case-insensitive, because HTTP header names are.

`validate` decides everything that can be decided without a network, and `send`
calls it first and again on every retry: only `http` and `https` urls with a
host, a known method, a positive timeout, and header names without spaces or
colons. A refusal never reaches the transport, so it never spends a retry.

Status classification is the five classes plus the one exception that matters:
`is_retryable_status` is true for 429 and for 5xx, false for everything else.
`should_retry(HttpError)` is true for `Transport` and `Timeout` only — an
`InvalidUrl` will still be invalid on the second attempt. `send_with_retry`
takes the attempt count (the first call counts as one) and returns the last
outcome, so a deterministic transport terminates instead of spinning.

Credentials: `redacted_url` drops userinfo, the query string and the fragment,
`is_sensitive_header` names the headers whose values are never rendered, and
`describe_request` prints the method, the redacted url, the timeout, the header
count and the body size — never a header value at all, sensitive or not.

Lane status: pure Polyglot, so it builds wherever `text.chars()` lowers — the
reference lane and the native lane. The native build keeps `Result<_, HttpError>`
typed, so the module's own variant dispatch survives lowering (NOTES.md, "An
enum the program declared, as the error of `Result`"); the socket it does not have lives one module over, in
`http_urllib`. The Zig lane's missing `.chars()` lowering (`zig-1` in
`docs/skipped-items.md`) applies here exactly as it does to `std:llm`, and the
C99 backend refuses the module's `Vec<Header>` (`http-1` in the same file).

## `http_urllib`

`http_urllib` is the transport `http` deliberately does not have: the reference
lane's real socket. It is the smallest module in the library, and the only one
that reaches outside the process.

```poly
match send_request(get("https://example.com/")) {
    Ok(response) => { println!("{}", response.status); }
    Err(problem) => { println!("{}", describe_error(problem)); }
}
```

`send_request` validates the request first — a malformed one never reaches the
network, so it never spends a retry — then hands it to the `__http_send` host
seam and decodes the reply back into `HttpResponse`. `transport` is the same
function shaped as the parameter `http.send` takes, so `send(request, transport)`
and `send_request(request)` are the two entry points, and
`send_request_with_retry` applies `http`'s retry policy with this transport under
it.

Three behaviours are worth stating because callers depend on them:

- a non-2xx status is a response, not an error: a 404 comes back as `Ok` with
  status 404 and its body intact, because that is what the server said;
- a redirect is returned, not followed: a 302 comes back with its `Location`
  header and the caller decides, so a redirect chain can never loop inside the
  library;
- only a failure to get any reply is an `Err`, and a timeout is its own variant
  (`HttpError::Timeout`) rather than a `Transport` whose message happens to
  mention time. Connection refused, DNS failure and a broken TLS handshake are
  `Transport`, with the reason as the message.

The envelope between the seam and this module is text, not JSON, because
`stdlib/json.poly` is still a stub: a status line, `name: value` lines, one blank
line, then the body verbatim. A header cannot contain a newline and the body
starts after the first blank line, so a body containing blank lines survives
unchanged — `parse_envelope` is public so that grammar can be tested without a
socket.

Lane status: the transport is the reference lane's. `__http_send` is implemented
in `backends/python/translator.py`; the native lane builds this module and its
stub refuses at the call with `the native lane has no http transport`, which is
the honest answer rather than a fake reply. The C99 backend refuses `std:http`
itself (`Vec<Header>`), and the Zig lane cannot lower `String::chars()`, so neither
can build this module at all. That is `http-1` in `docs/skipped-items.md`, now
narrowed to the lanes that still lack a socket.

## `http_socket`

`http_socket` is the same idea as `http_urllib` with nothing borrowed: the url
split, the request line, the headers and the reply parsing are Polyglot, and the
host seam underneath knows nothing about HTTP.

```poly
match fetch("http://example.com/health") {
    Ok(response) => { println!("{}", response.status); }
    Err(problem) => { println!("{}", describe_error(problem)); }
}
```

`parse_url` splits `scheme://host:port/target`, `build_request` writes the wire
format, `parse_reply` reads it back, and `exchange` is the whole trip. `fetch`
is `exchange(get(url))` for the common case, and `socket_transport` is the same
function in the shape `http.send` takes.

The seam is one primitive:

```text
__tcp_exchange(host, port, request, timeout_ms) -> Result<String, String>
```

open, write, read until the peer closes. That last clause is the framing rule,
and it is why every request carries `Connection: close`: EOF marks the end of
the message, so a body may contain anything, including a line that looks like a
header. A `Transfer-Encoding: chunked` body is decoded after the head is split
off, with extensions ignored and trailers consumed. A reply that carries both
`Content-Length` and chunked encoding is refused as `BadResponse`, because the
two framing rules can disagree; truncated bodies and invalid chunk-size lines
are refused the same way.

What is deliberately absent, each for a stated reason:

- `https` needs TLS — handshake, certificate verification, record framing. That
  is a seam of its own, so a https url is refused as an invalid request rather
  than quietly downgraded to plaintext;
- `POST` and friends need a body and `Content-Length` framing plus a different
  read loop, so they are refused by name;
- redirects are returned, not followed, exactly as in `http_urllib`;
- no cookies, proxies, HTTP/2, or IPv6 literals in the authority.

Lane status: the transport is the reference lane's. `__tcp_exchange` is
implemented in `backends/python/translator.py`; the native lane builds this module
too, and its stub refuses with `the native lane has no tcp seam`, so `exchange`
returns `HttpError::Transport` carrying that sentence — a failure a caller can
print, not a fabricated reply. The C99 and Zig lanes are blocked earlier and
cannot build `std:http` at all (`http-1`).

## `re`

`re` is a regular-expression engine written in Polyglot. It does not import
Python's `re` and there is no host seam under it: `re::compile` tokenizes the
pattern, a recursive-descent parser builds a tree, the tree is compiled to a
flat instruction program, and a backtracking virtual machine runs that program.
The whole path is in `stdlib/re.poly`, which makes the module both a regex
engine and a worked example of what the language can express on its own.

```poly
include!("std:re");

let number = re::compile("-?[0-9]+".to_string()).unwrap();
let found = number.find("-2048".to_string()).unwrap();
match found {
    Some(hit) => { println!("{} at {}", hit.text("-2048".to_string()), hit.start()); }
    None => { println!("no match"); }
}
```

### What a pattern may say

- Literal characters, and the escapes `\( \) \[ \] \| \* \+ \? \, \. \\ \^ \$ \-`.
  A backslash before anything else is a `compile:` error rather than a silent
  literal, so a typo shows up where it is written.
- Concatenation, alternative `a|b`, repetition `a*` `a+` `a?`, and the lazy
  forms `a*?` `a+?` `a??`, which give back one character at a time instead of
  the longest run.
- Counted repetition `a{3}`, `a{2,4}`, `a{3,}` and the lazy `a{2,4}?`. A
  bound above 1000 is a `compile:` error rather than an instruction program of
  that size, `{3,2}` is refused as backwards, and a `{` that does not open a
  count stays a literal, so `a{b}` still matches the text `"a{b}"`.
- Capture groups `( … )`. Numbering is by opening paren, left to right. `()`
  is an empty node: it captures an empty string and emits no instruction.
- Named groups `(?P<name>…)`. The name is a second way to address the same
  slot, so a named group is numbered as well: `(?P<year>\d\d\d\d)-(\d\d)`
  has group 1 for `year` and group 2 for the trailing month. Two groups may not
  share a name.
- Backreferences `\1`..`\9` and `(?P=name)`, which match the text an earlier
  group captured in the same attempt. The group has to be to the left and already
  closed: `(a)\2` and `(?P=year)` with no group of that name before them are
  `compile:` errors, not a group that quietly stays empty.
- Plain grouping `(?:…)`: it groups for precedence and gives a repetition
  something to hang on, and takes no capture slot.
- Lookahead `(?=…)` and `(?!…)`: the body has to match (or must not match)
  starting at the current position, and the match then continues from that same
  position. `Isaac (?=Asimov)` consumes the space and the name, not the word
  after it.
- Lookbehind `(?<=…)` and `(?<!…)`: the body has to match the text that ends at
  the current position. The body must be of fixed width — `(?<=ab|cd)` is two
  characters either way and is accepted, `(?<=a+)` and `(?<=a{2,3})` are
  `compile: lookbehind requires a fixed width` — because the engine starts the
  body that many characters to the left and requires it to end exactly where the
  assertion stood.
- The word boundaries `\b` and `\B`: a position test that is true (respectively
  false) when exactly one of the two neighbouring characters is a word
  character. A word character here is ASCII: letters, digits and `_`, the same
  set `\w` matches.
- `(?#…)` comments: the text is skipped by the tokenizer, so it costs no
  instruction and cannot affect the match. Unlike `x`-mode `#` comments it works
  with or without `flag_ignore_whitespace()`.
- The shorthand classes `\d` `\w` `\s` and their negations `\D` `\W` `\S`.
  `\w` is ASCII word characters — letters, digits and `_` — and `\s` is space,
  tab, newline and carriage return. A shorthand may join a class (`[\d_]`),
  and a negated one may be the whole class (`[\D]`, `[^\d]`); a negated one
  mixed with other members is refused rather than silently widened.
- One-character wildcard `.`, which matches a newline too.
- Character classes `[abc]`, `[a-z0-9_]`, and negation `[^0-9]`. Ranges are
  checked when the pattern is read, so `[z-a]` is a `compile:` error and not a
  class that silently matches nothing; `]` first and a trailing `-` are
  literals, and an empty `[]` is refused.
- Anchors `^` and `$`.

### Flags

`re::compile_with_flags(pattern, flags)` takes a word built from
`re::flag_case_insensitive()` (1), `re::flag_multiline()` (2) and
`re::flag_ignore_whitespace()` (4);

```poly
let engine = re::compile_with_flags("[a-c]+".to_string(), re::flag_case_insensitive()).unwrap();
println!("{}", engine.find("xxABCyy".to_string()).unwrap().unwrap().text("xxABCyy".to_string()));
```

- `flag_case_insensitive()` folds literal characters as the pattern is read, and
  folds both sides of a class test as it matches.
- `flag_multiline()` makes `^` and `$` mean "just after a newline" and "just
  before one" instead of the ends of the subject.
- `flag_ignore_whitespace()` is `x`: a space or tab outside a class is layout,
  and `#` starts a comment that runs to the end of the line, so a long pattern
  can be laid out over several lines. Inside `[...]` both stay characters,
  because a class is the only place a space can be named.
- There is no `s`/dotall flag: `.` matches a newline with or without flags, and
  that predates the flag word, so a flag that changed nothing would be a trap.
- A flag word with an unknown bit is `compile: unknown flag bits; use
  flag_case_insensitive(), flag_multiline() and flag_ignore_whitespace()`, and a
  negative one is refused by name.

### The surface

Compile: `compile(pattern)`, `compile_with(pattern, flags, budget)`,
`compile_with_flags(pattern, flags)`, `compile_with_budget(pattern, budget)`.
Each answers `Result<Regex, String>`. `escape(text)` quotes a literal string for
use as a pattern, `is_valid(pattern)` and `is_valid_with(pattern, flags)` answer
the same question as compiling without keeping the `Regex`, and
`error_kind(message)` classifies a failure as `"compile"`, `"invalid"`,
`"runtime"` or `""` so a caller can react to a class of failure instead of
matching on prose.

`ReCache` is a pattern-to-engine cache with `compile(pattern)`,
`compile_with(pattern, flags)` (both answering `Result<Regex, String>`),
`get(pattern)` (an already-cached engine or `None`), `count()`, `hits()`,
`misses()` and `forget()`. The key is the source text plus the flag word, so two
spellings of one pattern are two entries; a pattern that fails to compile is not
remembered, so a typo cannot pin an error in place.

On `Regex`: `is_match(text)`, `re_match(text)` (anchored at position 0),
`re_search(text)` and its alias `find(text)` (leftmost match anywhere),
`find_all(text)` (`Vec<Match>`), `find_iter(text)` (`Vec<(i64, i64)>` start/end
pairs, no `Match` objects), `split(text, Option<i64>)`, `split_n(text, n)`,
`split_keep(text, Option<i64>)` and `split_keep_n(text, n)` (each separator kept
as its own piece, so the pieces concatenate back to the subject),
`sub(text, repl, Option<i64> count)`, `sub_first(text, repl)`,
`sub_all(text, repl)`, `sub_n(text, repl, n)`, `pattern()`, `flags()`,
`group_count()`, `group_names()` (one entry per group, `""` for an unnamed one),
`group_index(name)` (`-1` when no group has it),
`group_by_name(name, text)` (`Result<Option<String>, String>`; an unknown name is
`invalid:`), `prefix()` (the literal text every match must begin with, after
folding — empty when the pattern can start with anything), `trace(text)`
(`Vec<String>`, one line per instruction entered plus `start n` / `matched a..b`
/ `no match`) and `debug_dump()`.

On `Match`: `start`, `end`, `length`, `text(source)`, `group(index, source)`
(`Option<String>`), `groups(source)` (`Vec<Option<String>>`, index 0 is the whole
match), `group_count`, `group_start`/`group_end` (`-1` when the group did not
take part), and `describe(source)`, one line naming the span and the groups.

### What the answers mean

- `re_match` is anchored at position 0, `re_search`/`find` are not. All of them
  return `Result<Option<Match>, String>`, so a failed match and a runaway pattern
  are different answers rather than the same `None`.
- The match is the leftmost one, and inside one start position `*`, `+` and `?`
  are greedy with backtracking: `a+a` on `"aaa"` matches all three characters.
  `a|ab` on `"ab"` matches `"a"`, because the first branch that succeeds at the
  leftmost position wins; a longer branch does not win for being longer.
- A counted repetition is unrolled into that many copies when the pattern is
  compiled, not counted at run time: `a{2,4}` is two required `a`s and two
  optional ones, so backtracking behaves exactly as it does for `a+`. The price
  is that a large `{n}` makes a large program, which is why the bound is capped
  at 1000. `a{2}{3}` is accepted and means six copies, where Python's `re`
  refuses a stacked quantifier as `multiple repeat`.
- A backreference compares character by character against what the group
  captured, and under `flag_case_insensitive()` it folds both sides. If the group
  did not take part in the attempt, the backreference fails rather than matching
  an empty string: `(a)?\1` does not match `"a"`, and does match `"aa"`.
- An assertion consumes nothing, so `a(?=b)` on `"ab"` matches the single
  character `"a"` and a pattern that is only an assertion matches at every
  position. `find_all` therefore steps one character forward after a zero-width
  match rather than reporting the same position forever.
- A capture inside an assertion is kept when the assertion succeeds, and a
  capture inside a lookahead is a group of the whole pattern like any other:
  `(?=(a))\w` on `"abc"` has group 1 `"a"`. A failed assertion keeps nothing —
  `(?!(a))b` on `"b"` leaves group 1 unset.
- A repetition whose body can only match nothing still loops: `(?=a)*` spends
  the step budget and reports `runtime:`, exactly as `(a*)*` does. Nothing in
  the engine detects a zero-width loop, so a pattern that repeats an assertion
  is a pattern that will run out of budget.
- Every index in this module counts characters, not bytes: `..` on `"日本"` is a
  two-character match.
- Without `flag_multiline()`, `$` is the end of the subject and nothing else:
  `a$` does not match `"a\n"`, which is the one place this engine is stricter
  than Python's `re`.
- `find_all`, `split`, `sub` and friends step one character forward when a match
  is zero-width, so `a*` on `"ba"` reports matches at `(0,0)`, `(1,2)`, `(2,2)`
  instead of looping at one position.
- `split(text, max_split)` counts cuts, not pieces: `max_split = 2` on
  `"a,b,c,d"` gives three pieces, `["a", "b", "c,d"]`, and a limit of `0` gives
  the text back unchanged; `Option` is `None` for no limit. `split_n` is the
  same call with a plain `i64`.
- `sub(text, repl, Some(n))` replaces at most `n` matches; `sub_first` is
  `Some(1)` and `sub_all` is `None`. A replacement string expands `$0`..`$9` to
  a group's text. `$` before a non-digit, and a number past the last group, stay
  literal rather than expanding to nothing — a mistake in a replacement should
  be visible.
- Slicing and replacement build their text once (`Vec<String>` then `join`),
  so a long subject or a replacement that expands many groups is linear in the
  output rather than quadratic in it.
- A pattern that must begin with literal text only enters the machine at
  positions where that text sits, so `find` for a rare needle over a long
  subject is a scan, not a run per position. `prefix()` shows what the engine
  found; a pattern led by a class, `.`, an anchor or a repetition has none.
- The engine guards against a pattern that can match the empty string forever:
  `(a*)*` on a subject with no `a` would loop, so a step budget (2,000,000 by
  default) turns it into `runtime:`. The budget is per operation, not per start
  position: one `re_search` over a long subject may spend the whole budget, and
  a search that fails late still costs what it walked. `compile_with_budget`
  sets a smaller one; a budget below 1,000 is refused as `invalid:`.

### What is deliberately absent

POSIX classes `[[:alpha:]]`, `\p{…}` script and category classes, `s`/dotall
(a flag that changes nothing, because `.` already matches a newline), variable
width lookbehind, and case folding outside ASCII. A Unicode property test needs
tables this module does not carry; a variable-width lookbehind needs a
sub-machine that can run backwards and stop at a set of positions rather than
one, which is a different machine from the one here.

The list is in `docs/skipped-items.md`, where `re-2` is now empty: named groups
landed in v0.3, backreferences and counted repetition in v0.4, lookaround and
word boundaries in v0.5. An extension this engine does not have is refused by
name rather than read as a plain group:

    compile: (? opens only (?:, (?P<name>, (?=, (?!, (?<=, (?<! and (?#

and `(?<` with anything after it but `=` or `!` is
`compile: (?< opens only (?<= and (?<!`.

The reference lane rewrites every `x.find(y)` to one helper before it knows the
receiver's type, so `Regex::find` relies on that helper handing a non-`str`
receiver back to its own method; `String::find` keeps its `Option<i64>`-of-bytes
answer either way. `tests/test_stdlib_re.py` pins both directions.

Lane status: the reference (Python) lane today, and the reason is the language
surface, not a seam — `re` has none. The Zig backend refuses `Vec::clone`
(`E008`), which the compiler calls on every compiled program, and the C99
backend refuses `Vec<ReToken>` and every other `Vec<T>` this module walks.
Neither gap is specific to `re`; both are the same gaps the other `Vec`-heavy
modules meet.

## `selenium`

`selenium` drives a real browser from Polyglot: it opens one, navigates, waits
for a CSS selector, types into that element, clicks it, reads a DOM attribute,
runs a script, scrolls, and reads the page or a PNG back. It is the one module in the library whose job is to control a program
outside the process.

```poly
include!("std:selenium");

fn main() -> i64 {
    let browser = selenium::open_browser_with("chrome".to_string(), true, 20).unwrap();

    browser.navigate_to("https://example.com".to_string()).unwrap();
    let box = browser.wait_for_css("#search").unwrap();
    box.type_text("polyglot".to_string()).unwrap();
    box.click().unwrap();

    println!("{}", browser.get_html().unwrap().len());
    browser.close_browser().unwrap();
    0
}
```

`open_browser(kind)` takes the defaults — visible, 1280x720, 15 seconds;
`open_browser_with(kind, headless, timeout_sec)` is the same with the two
settings a CI run changes; `config(kind)` starts a full `BrowserConfig` for
`.with_window`, `.with_proxy`, `.with_user_agent`, `.with_download_dir`,
`.with_arg`/`.with_args`, `.with_page_load_strategy`, `.with_implicit_wait_ms`
and `.with_strict_file_interactability`, `.with_accept_insecure_certs`,
`.with_incognito`, `.with_language`, `.with_binary_path`,
`.with_debugger_address`, `.with_disable_images`, `.with_profile`,
`.with_mobile_device` and `.with_unhandled_prompt` (driver policy for an alert
that opens while a command runs: `dismiss`, `accept`, `ignore` or empty),
and `open_with_config` opens it. Every
field is sent to the seam and applied to the browser options. `kind`, `timeout`,
`is_headless` keep their short names and `get_kind`, `get_timeout` match the
rest of the getters; `with_page_load_strategy` normalizes its value to lowercase
before it is stored. A page-load strategy other than `normal`, `eager` or `none`,
a negative implicit wait, or a timeout above 86400 seconds (the seam takes
milliseconds, so the bound keeps the multiplication inside i64) is refused with
`invalid` before the seam is asked. `navigate_to` accepts `http://`, `https://`,
`file://` and `about:blank` (the browser terminates TLS itself, so this module
needs no TLS seam); `data:` and `javascript:` stay refused.
`wait_for_css` uses the browser's default timeout and `wait_for_css_within` takes
one of its own. `query_all_css(selector)` returns every match as a
`Vec<Element>`, in document order, and `query_all_css_within` takes a timeout of
its own; `query_all_css_or_empty` is the same lookup with "none" spelled as an
empty vector. `wait_for_css_visible` waits for the element to exist and be
visible, and `wait_for_css_clickable` for it to be visible and enabled, each in
one wait; `wait_for_any_css(selectors)` waits for the first selector in a list
to appear and returns a `Found` with `element()` and `matched_selector()`, and
`wait_for_count(selector, count)` waits until at least `count` elements match
and returns them; every one has a `_within` form taking its own timeout.
`wait_for_url_equals` and `wait_for_title_equals` are the exact-match waits next
to the `_contains` pair. An element also stores the timeout it was found under, so
`element.query_all_css(".cell")` searches **inside** that element and inherits
the browser's timeout — the same selector on a page with two tables answers with
the rows of the one element the call was made on. `element` also remembers the
strategy that found it: `strategy_name()` reports it and `selector_value()` is
the lookup value (`css_selector()` returns the same value and is kept for
compatibility). `element` exposes `click`, `type_text`, `get_text`,
`get_attribute` (DOM attribute), `get_property` (DOM property as text),
`get_css_value`, `clear`, `scroll_into_view`, `hover`, `double_click`, `submit`,
`right_click`, `click_and_hold`, `upload_file`, `screenshot_png`,
`get_text_trimmed` (the text with surrounding whitespace removed), `get_rect`
(an `ElementRect` with `x`, `y`, `width`, `height`), `get_attributes` (every
DOM attribute as `(name, value)` pairs; an empty value keeps its pair),
`describe` (a short `<tag strategy=value>` line for a log), `is_stale` (the
immediate check next to `wait_until_stale`), `wait_until_text_contains`,
`query_all_css`, `find`, `find_all`, the state checks, the element-level waits,
and `select()`. `browser` exposes `get_title`, `execute_js`, `scroll_to`,
`wait_page_ready`, `get_html`, `screenshot_png`, navigation helpers, `find`,
`find_all`, `find_or_empty`, capabilities, cookies, storage, window geometry,
alerts, frames, windows, waits for url and title, `drag_and_drop`, `key_down`,
`key_up` and `close_browser`. `scroll_into_view` centers the
element rather than scrolling it to the top edge, where a sticky header would sit
over it and swallow the click that follows; `get_attribute` reports an absent
attribute as `element` instead of an empty string, because "absent" and "empty"
are different answers. Closing twice
is allowed, so an error path may close before returning without the final close
becoming a second failure. There is no `defer` to lean on: the statement is
lexed but not lowered by the reference backend (`defer-1`), so a browser is a
process the caller closes.

A `<select>` element is handled through `element.select()`: a `Select` value
with `select_by_visible_text`, `select_by_value`, `select_by_index`,
`deselect_by_visible_text`, `deselect_by_value`, `deselect_by_index`,
`deselect_all`, `options` and `selected_options` (visible texts), `option_values`
and `selected_values`, and `is_multiple`. Empty text or value and a negative
index are refused with `invalid` before the seam is asked.

`element.upload_file(path)` types a file path into a file input.
`element.right_click()`, `element.click_and_hold()` and
`browser.drag_and_drop(source, target)` use Selenium action chains.
`browser.key_down(key)` and `browser.key_up(key)` hold and release a key; common
names such as `SHIFT` or `CONTROL` map to Selenium's `Keys` constants and any
other string is sent as-is. `browser.drag_and_drop_by_offset(source, x, y)` drags
by an offset instead of onto another element.
`wait_for_url_contains`, `wait_for_title_contains`, `element.wait_until_clickable`,
`element.wait_until_stale` and `element.wait_until_text_contains` each have a
`_within` form that takes its own timeout in seconds. `element.screenshot_png()`
returns the element image as PNG bytes.

Timeouts can also change while a browser is open: `set_page_load_timeout(ms)`,
`set_script_timeout(ms)` and `set_implicit_wait(ms)` take milliseconds and reach
the driver. `execute_async_js(script, args, timeout_ms)` runs an asynchronous
script that calls its last argument when done and returns text the same way
`execute_js` does. `window_size()` and `window_position()` return `WindowSize`
(`width`, `height`) and `WindowPosition` (`x`, `y`) instead of a four-item
vector, and window positions may be negative on a multi-monitor desktop.
`window_handles_count()` and `alert_is_present()` are the convenience checks next
to `window_handles()` and `alert()`. `find_by_text(text)` and
`find_all_by_text(text)` look for an element whose visible text contains the
text (an XPath `contains(normalize-space(.), ...)` lookup; the element's
strategy reads `text`), with `_within` forms. `debug_state()` returns a short
multi-line snapshot (url, title, window count, frame count, alert state) where
an unreadable part is named by its error kind instead of failing the call.
`screenshot_to_file(path)` and `print_to_pdf(path)` write through the seam, and
`set_download_dir(path)` changes the download directory at runtime on
Chromium-based browsers (Firefox reports `unsupported`). `By::from_name(name,
value)` builds a lookup from a strategy name and refuses an unknown name with
`invalid`. `By::text` / `find_by_text_exact` match trimmed visible text exactly
(so `"Save"` does not match `"Save changes"`), and `find_by_text_matches` /
`find_all_by_text_matches` take a regular expression; an invalid pattern is
`invalid` before the browser is asked. Text lookups choose the deepest matching
element. `By::role_name`, `find_by_role_name` and `find_all_by_role_name` match
accessible role plus accessible name; `find_by_role` and `find_by_label` use
computed roles and names too (explicit role, implicit tag role, `aria-labelledby`,
`aria-label`, associated label, `alt`). `element.get_aria_role()`,
`get_accessible_name()` and `browser.aria_snapshot()` expose that information.
`execute_js_typed` passes JSON values as real script arguments, and
`element.execute_js` / `execute_js_typed` pass the element itself as
`arguments[0]`. `block_urls(patterns)` blocks matching requests on Chromium
(Firefox reports `unsupported`), `recent_actions(limit)` returns the last module
actions for an error report, and `release_all_elements()` / `element.release()`
free handles before the browser closes (a released handle is `detached`;
handles are also cleared by navigation).

`support_level(kind, feature)` returns `full`, `partial`, `unsupported` or
`unknown` for a browser and feature, and `support_matrix()` returns every row
as a `SupportEntry` with `browser()`, `feature()`, `level()` and `note()`.
Known features are `url_blocking`, `network_conditions`, `performance_logs`,
`console_logs`, `cdp`, `network_idle`, `downloads`, `print_pdf`, `a11y`,
`text_matches`, `same_site_cookies`, `session_files`, `diagnostics`,
`upload_files` and `frames`; `block_urls` is an alias for `url_blocking`.
`browser.feature_support(feature)` gives the same answer for the open browser.
Firefox reports `unsupported` for CDP, URL blocking, network conditions and
performance logs, and `partial` for browser logs, network idle and print-to-pdf.

`deadline(seconds)` and `deadline_from_ms(ms)` return a `Deadline` with
`remaining_ms()`, `remaining_sec()` and `is_expired()`. `wait_for_css_until`,
`wait_for_css_visible_until`, `wait_for_url_contains_until`,
`wait_for_title_contains_until`, `wait_for_js_true_until`, `find_retry_until`
and `retry_action_until` share that deadline instead of taking a new timeout
per call. `retry_policy(attempts, total_sec)` returns a `RetryPolicy` with
`with_delay(initial_ms, max_ms)`, `max_attempts()`, `total_sec()`,
`initial_delay_ms()` and `max_delay_ms()`. `retry_action_report` returns a
`RetryReport` (`succeeded()`, `attempts()`, `last_error()`, `elapsed_ms()`,
`error_info()`, `message()`) for both success and failure;
`retry_action_with_policy` returns the failure string as usual.

`element.actionability()` returns an `Actionability` with `is_visible()`,
`is_in_viewport()`, `is_enabled()`, `is_covered()`, `covering()`, `reason()`,
`is_clickable()` and `why_not_clickable()`. `element.why_not_clickable()`
returns `clickable` or the reason it is blocked. `element.click_when_ready(sec)`
and `element.type_when_ready(text, sec)` wait on actionability before acting.
`browser.diagnostics_bundle(dir, prefix)` writes a private bundle to `dir`:
screenshot, page HTML, state, ARIA snapshot, console log, performance log and
recent actions. It returns a `DiagnosticsBundle` with the file paths, `files()`,
`errors()`, `url()`, `title()` and `summary()`. A part that cannot be read is
recorded in the errors list and state file while the other parts are still written.

`Browser` methods `press_key(key)` hold and release one key, and
`shortcut(modifier, key)` holds a modifier around a key. `wait_for_download_result`
returns a `Download` (`path()`, `name()`, `size()`, `is_complete()`) after the
file size stops changing. `wait_for_new_download(dir, sec)` watches a directory
for a new non-partial file and returns the same type.

`inspect_session(path)` validates a session file without changing the browser
and returns a `SessionInfo` (`version()`, `format()`, `origins()`, `cookie_count()`,
`local_storage_count()`, `session_storage_count()`, `page_count()`, `summary()`).
New session files write `version: 1`; files with no version are read as legacy
version `0`, and versions above `1` are refused with `invalid`. `load_session`
validates the file before restoring it.

`browser_pool(config, max_size)` returns a `BrowserPool` with `checkout()`,
`release(browser)`, `close_all()`, `idle_count()`, `max_size()`, `created_count()`
and `checked_out_count()`. `release` resets cookies and web storage and returns
the browser to a blank page; if the pool is full or the reset fails the browser
is closed instead of reused. A pool created with an unsupported browser name is
refused with `unsupported`.

`capabilities()` returns a `Vec<String>` of feature names, `supports(name)`
checks that list (case-insensitively; a seam failure reads as `false`), and
`capabilities_detailed()` returns the raw name/value pairs.
`cookies()` returns a `Vec<Cookie>` (also spelled `get_all_cookies()`, and
`get_cookie(name)` finds one or `None`), where a `Cookie` reports
`name`, `value`, `domain`, `path`, `is_secure`, `is_http_only`, `same_site`
and `expiry_sec` (0 when it has no expiry). `add_cookie(name, value)` adds a
plain cookie, `add_cookie_full(name, value, domain, path, secure, http_only,
expiry_sec)` sets the extra fields, and `add_cookie_same_site` also sets
`Strict`, `Lax` or `None`. Cookie fields are escaped on the seam boundary, so a
value with a tab or a newline survives a round trip. `cookie.redacted()` and
`browser.cookies_redacted()` hide values for logs, and `selenium::redact_cookie`
is the same helper from outside the module.

`save_session` writes cookies, origin and web storage to a private file
(permissions 0600 on POSIX); `save_session_multi(path, urls)` stores one
snapshot per url, and `load_session` restores both formats, restoring each
origin in turn for the multi format. `load_session` refuses a file from another
origin and refuses the old string-cookie format. A `Frame` carries its saved
path (`saved_path()`), can `restore()` itself later, and `browser.frame_path()`,
`frame_depth()` and `restore_frame_path(path)` save and restore nested frame
context; `with_frame` restores the previous path, even when nested.

The real seam is exercised only when `selenium` and a browser are installed.
Tests open headless chrome, firefox or edge on local pages, selected by
`SELENIUM_BROWSER`, and check the title, lookup, click, script, new script
bridges, sessions, actionability, text matches and diagnostics. They skip when
`selenium` is absent or the browser does not start. CI has a browser matrix for
chrome, firefox and edge. The rest of the suite uses the fake seam.

Every failure is a `String` of the form `kind: detail`, and `error_kind` splits
the kind back out so a caller branches on behaviour instead of on prose:
`unsupported` (this module will not drive that browser, or that url scheme),
`invalid` (an argument refused here before the seam is asked), `not-installed`
(the `selenium` package or its driver is missing), `launch`, `navigation`,
`timeout`, `element`, `detached`, `intercepted` (a click was covered or the
element was not interactable). `intercepted` is retryable like `timeout`,
`detached`, `navigation` and `launch`. `error_info(message)` returns an
`ErrorInfo` with `kind()`, `detail()`, `is_retryable()` and `message()`, and
`error_detail(message)` returns the text after the first `: `.

A batch lookup is a snapshot, not a live view: the wait ends when the *first*
element appears, so a page that appends rows while the call runs yields the rows
that existed at that moment, and the next call sees the rest. A batch that finds
nothing is a `timeout` error and never an empty vector — a caller looping over
the result cannot otherwise tell "the page has none of these" from "none
appeared in time", so the module refuses to claim the first when it means the
second.

`query_all_css_or_empty` only swallows a zero-match `timeout`; every other
failure still surfaces, so an empty vector means "the page was read and nothing
matched", never "the call failed".

`execute_js(script, args)` returns **text**, not a value of its own type: the
language has no `Any`, so a script result is a string as-is, `null` as `""`, and
anything else as JSON — hand a container to `std:json_text` rather than expecting
this module to have a scripting type. Arguments are passed as strings, which is
what a selector or a cookie name needs and what a DOM node deliberately cannot be
(no element crosses into a script). A script that throws is `element`, never a
panic.

The seam is all `Result`-shaped, and a handle is an integer index — never a
pointer. The complete seam is listed below.

```text
__selenium_open(kind, headless, width, height, timeout_ms, proxy, user_agent,
                download_dir, args, page_load_strategy, implicit_wait_ms,
                strict_file_interactability)      -> Result<i64, String>

__selenium_goto(handle, url)                       -> Result<(), String>
__selenium_back(handle)                            -> Result<(), String>
__selenium_forward(handle)                         -> Result<(), String>
__selenium_refresh(handle)                         -> Result<(), String>
__selenium_current_url(handle)                     -> Result<String, String>
__selenium_get_title(handle)                       -> Result<String, String>
__selenium_wait_ready(handle, timeout_ms)          -> Result<(), String>
__selenium_wait_url(handle, fragment, timeout_ms)  -> Result<(), String>
__selenium_wait_title(handle, fragment, timeout_ms) -> Result<(), String>
__selenium_wait_url_equals(handle, url, timeout_ms) -> Result<(), String>
__selenium_wait_title_equals(handle, title, timeout_ms)
                                                   -> Result<(), String>
__selenium_wait_css_condition(handle, selector, condition, timeout_ms)
                                                   -> Result<i64, String>
__selenium_wait_any_css(handle, selectors, timeout_ms)
                                                   -> Result<String, String>
__selenium_wait_count(handle, selector, expected_count, timeout_ms)
                                                   -> Result<Vec<i64>, String>
__selenium_wait_text(element, fragment, timeout_ms) -> Result<(), String>
__selenium_set_timeout(handle, which, ms)          -> Result<(), String>

__selenium_wait_css(handle, selector, timeout_ms)  -> Result<i64, String>
__selenium_query_all_css(handle, selector, timeout_ms)
                                                   -> Result<Vec<i64>, String>
__selenium_query_all_css_in(element, selector, timeout_ms)
                                                   -> Result<Vec<i64>, String>
__selenium_find(handle, strategy, value, timeout_ms)
                                                   -> Result<i64, String>
__selenium_find_all(handle, strategy, value, timeout_ms)
                                                   -> Result<Vec<i64>, String>
__selenium_find_in(element, strategy, value, timeout_ms)
                                                   -> Result<i64, String>
__selenium_find_all_in(element, strategy, value, timeout_ms)
                                                   -> Result<Vec<i64>, String>
__selenium_find_by_text(handle, text, timeout_ms)  -> Result<i64, String>
__selenium_find_all_by_text(handle, text, timeout_ms)
                                                   -> Result<Vec<i64>, String>

__selenium_click(element)                          -> Result<(), String>
__selenium_send_keys(element, text)                -> Result<(), String>
__selenium_text(element)                           -> Result<String, String>
__selenium_get_attr(element, name)                 -> Result<String, String>
__selenium_get_property(element, name)             -> Result<String, String>
__selenium_get_attributes(element)                 -> Result<String, String>
__selenium_shadow_root(handle, element_handle)     -> Result<i64, String>
__selenium_shadow_root_all(handle, element_handle) -> Result<Vec<i64>, String>
__selenium_active_element(handle)                  -> Result<i64, String>
__selenium_element_screenshot_to_file(element_handle, path)
                                                   -> Result<(), String>
__selenium_css_value(element, name)                -> Result<String, String>
__selenium_element_is_stale(element)               -> Result<bool, String>
__selenium_clear(element)                          -> Result<(), String>
__selenium_scroll_into_view(element)               -> Result<(), String>
__selenium_hover(element)                          -> Result<(), String>
__selenium_double_click(element)                   -> Result<(), String>
__selenium_submit(element)                         -> Result<(), String>
__selenium_right_click(element)                    -> Result<(), String>
__selenium_click_and_hold(element)                 -> Result<(), String>
__selenium_context_click(element_handle)           -> Result<(), String>
__selenium_move_to_element(element_handle)         -> Result<(), String>
__selenium_move_by_offset(handle, x, y)            -> Result<(), String>
__selenium_pause(handle, milliseconds)             -> Result<(), String>
__selenium_upload(element, path)                   -> Result<(), String>
__selenium_element_is_displayed(element)           -> Result<bool, String>
__selenium_element_is_enabled(element)             -> Result<bool, String>
__selenium_element_is_selected(element)            -> Result<bool, String>
__selenium_element_tag_name(element)               -> Result<String, String>
__selenium_element_rect(element)                   -> Result<Vec<i64>, String>
__selenium_element_screenshot(element)             -> Result<Vec<u8>, String>
__selenium_wait_clickable(element, timeout_ms)     -> Result<(), String>
__selenium_wait_stale(element, timeout_ms)         -> Result<(), String>

__selenium_select(element, action, value)          -> Result<(), String>
__selenium_select_options(element, which)          -> Result<Vec<String>, String>
__selenium_select_is_multiple(element)             -> Result<bool, String>

__selenium_html(handle)                            -> Result<String, String>
__selenium_screenshot(handle)                      -> Result<Vec<u8>, String>
__selenium_execute_js(handle, script, args)        -> Result<String, String>
__selenium_execute_async_js(handle, script, args, timeout_ms)
                                                   -> Result<String, String>
__selenium_drag_and_drop_offset(source, x, y)      -> Result<(), String>
__selenium_screenshot_to_file(handle, path)        -> Result<(), String>
__selenium_print_pdf(handle, path)                 -> Result<(), String>
__selenium_screenshot_base64(handle)               -> Result<String, String>
__selenium_get_pdf(handle)                         -> Result<Vec<u8>, String>
__selenium_log_types(handle)                       -> Result<Vec<String>, String>
__selenium_get_log(handle, log_type)               -> Result<Vec<String>, String>
__selenium_clear_console_log(handle)               -> Result<(), String>
__selenium_network_conditions(handle)              -> Result<Vec<String>, String>
__selenium_set_network_conditions(handle, offline, latency, download, upload)
                                                   -> Result<(), String>
__selenium_execute_cdp(handle, command, params_json)
                                                   -> Result<String, String>
__selenium_set_download_dir(handle, path)          -> Result<(), String>
__selenium_scroll_to(handle, x, y)                 -> Result<(), String>
__selenium_quit(handle)                            -> Result<(), String>
__selenium_is_closed(handle)                       -> Result<bool, String>
__selenium_quit_all()                              -> Result<(), String>
__selenium_capabilities(handle)                    -> Result<String, String>
__selenium_capabilities_detailed(handle)           -> Result<String, String>
__selenium_alert_present(handle)                   -> Result<bool, String>
__selenium_get_cookies(handle)                     -> Result<String, String>
__selenium_add_cookie(handle, name, value)         -> Result<(), String>
__selenium_add_cookie_full(handle, name, value, domain, path, secure,
                           http_only, expiry_sec)  -> Result<(), String>
__selenium_delete_cookie(handle, name)             -> Result<(), String>
__selenium_delete_all_cookies(handle)              -> Result<(), String>
__selenium_get_storage(handle, area, key)          -> Result<String, String>
__selenium_set_storage(handle, area, key, value)   -> Result<(), String>
__selenium_remove_storage(handle, area, key)       -> Result<(), String>
__selenium_storage_keys(handle, area)              -> Result<Vec<String>, String>
__selenium_storage_contains(handle, area, key)     -> Result<bool, String>
__selenium_storage_size(handle, area)              -> Result<i64, String>
__selenium_storage_all(handle, area)               -> Result<Vec<String>, String>
__selenium_clear_storage(handle, area)             -> Result<(), String>
__selenium_window_rect(handle)                     -> Result<Vec<i64>, String>
__selenium_set_window_rect(handle, x, y, width, height)
                                                   -> Result<(), String>
__selenium_maximize_window(handle)                 -> Result<(), String>
__selenium_alert_text(handle)                      -> Result<String, String>
__selenium_alert_accept(handle)                    -> Result<(), String>
__selenium_alert_dismiss(handle)                   -> Result<(), String>
__selenium_alert_send_keys(handle, text)           -> Result<(), String>
__selenium_frame_count(handle)                     -> Result<i64, String>
__selenium_switch_frame(handle, index)             -> Result<i64, String>
__selenium_switch_frame_by_element(handle, element_handle)
                                                   -> Result<i64, String>
__selenium_default_content(handle)                 -> Result<(), String>
__selenium_parent_frame(handle)                    -> Result<(), String>
__selenium_window_handles(handle)                  -> Result<String, String>
__selenium_current_window(handle)                  -> Result<String, String>
__selenium_switch_window(handle, window_handle)    -> Result<(), String>
__selenium_new_tab(handle, url)                    -> Result<String, String>
__selenium_close_window(handle)                    -> Result<(), String>
__selenium_drag_and_drop(source, target)           -> Result<(), String>
__selenium_key_down(handle, key)                   -> Result<(), String>
__selenium_key_up(handle, key)                     -> Result<(), String>

__selenium_execute_js_element(element, script, args) -> Result<String, String>
__selenium_execute_js_typed(handle, script, args_json)
                                                   -> Result<String, String>
__selenium_execute_js_element_typed(element, script, args_json)
                                                   -> Result<String, String>
__selenium_find_by_text_exact(handle, text, timeout_ms)
                                                   -> Result<i64, String>
__selenium_find_all_by_text_exact(handle, text, timeout_ms)
                                                   -> Result<Vec<i64>, String>
__selenium_find_by_text_matches(handle, pattern, timeout_ms)
                                                   -> Result<i64, String>
__selenium_find_all_by_text_matches(handle, pattern, timeout_ms)
                                                   -> Result<Vec<i64>, String>
__selenium_accessible_name(element)                -> Result<String, String>
__selenium_aria_role(element)                      -> Result<String, String>
__selenium_aria_snapshot(handle)                   -> Result<String, String>
__selenium_release(element)                        -> Result<(), String>
__selenium_release_all(handle)                     -> Result<(), String>
__selenium_click_and_wait_navigation(element, timeout_ms)
                                                   -> Result<(), String>
__selenium_add_cookie_same_site(handle, name, value, domain, path, secure,
                                http_only, expiry_sec, same_site)
                                                   -> Result<(), String>
__selenium_write_private(path, text)               -> Result<(), String>
__selenium_upload_files(element, paths)            -> Result<(), String>
__selenium_frame_depth(handle)                     -> Result<i64, String>
__selenium_frame_path(handle)                      -> Result<String, String>
__selenium_restore_frame_path(handle, path)        -> Result<i64, String>
__selenium_switch_frame_name(handle, name)         -> Result<i64, String>
__selenium_recent_actions(handle, limit)           -> Result<Vec<String>, String>
__selenium_block_urls(handle, patterns)            -> Result<(), String>
__selenium_actionability(element)                  -> Result<String, String>
__selenium_find_by_text_matches_in(element, pattern, timeout_ms)
                                                   -> Result<i64, String>
__selenium_find_all_by_text_matches_in(element, pattern, timeout_ms)
                                                   -> Result<Vec<i64>, String>
__selenium_list_dir(handle, path)                  -> Result<Vec<String>, String>
```

A missing `selenium` package is a failed *call*, not an import error: the module
still compiles and runs on a machine with no browser, and the failure names the
reason. That is what makes the suite runnable in CI — the tests install
`tools.fault_injection.selenium_seam` instead of a browser, so the assertion is
on what the module *asked* the browser to do (which url, which timeout in
milliseconds, which element handle) and on every failure path, none of which a
live browser can be made to produce on demand.

Lookups use a `By` value (`css`, `xpath`, `link_text`, `partial_link_text`,
`tag_name`, `name`, `class_name`, `id`, `role`, `role_name`, `label`,
`placeholder`, `test_id`, `text_exact`, and `shadow`) so one code path handles
every strategy. `By::shadow` crosses open shadow roots with `>>>`:
`my-card >>> button`. From another module, `selenium::by_css`,
`selenium::by_shadow`, `selenium::by_text`, `selenium::by_role`,
`selenium::by_role_name` and `selenium::by_label` build a `By` to pass to
`find`, `find_retry` or `retry_action`.

`wait_for_js_true` polls any script for a true result.
`wait_for_network_idle` waits for a complete document and a stable resource
count; on Chromium the module also counts in-flight `fetch` and XHR calls, so a
request that has no performance entry yet keeps the wait busy. `wait_for_value`
waits for an input value, `wait_for_css_settled` waits until an element's box
stops moving and no tracked request is in flight, and `element` has
`wait_until_attribute`, `wait_until_attribute_contains`, `wait_until_property`
and `wait_until_css_value`. `element.click_and_wait_navigation` and
`browser.wait_for_navigation` wait for a url change and a complete document
under one timeout. `element.upload_files(paths)` uploads several files at once.
`wait_for_download` waits for the file size to stop changing before it reports
success. `find_retry`,
`refind` and `retry_action` re-find elements with growing delays and a total
deadline. `with_frame` always returns to the top-level document and
`with_window` restores the previous window, even on failure. `console_errors`,
`wait_for_console_error` and `failed_requests` summarize the browser and
performance logs. `cdp_emulate_device_ex` and `cdp_set_geolocation_precise`
accept decimal text, and CDP calls on Firefox fail early with `unsupported`.
Frames, alerts and window handles have handle types, `capabilities` returns the
feature names as a `Vec<String>`, and `supports` checks that list. What is
deliberately absent: Safari (`sel-4`). Lane status: the reference lane's, because the seam lives in
`backends/python/translator.py` and nowhere else.

## Notes

- Functions that can fail return `Option`, not a sentinel. `factorial(21)`
  and `next_power_of_two` at overflow return `None`.
- `find_char_index` counts characters, not bytes, so a multi-byte character
  before the match still gives the expected index.
- `div_floor` and `mod_floor` round toward negative infinity, unlike `/` and
  `%`, and return `None` when the divisor is zero.
