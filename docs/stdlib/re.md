# std:re

std:re — regular expressions, parsed and run by this language.

No host regular expression library sits under this module. A pattern is
tokenized, parsed by a recursive-descent parser into a tree, compiled to a
flat instruction program, and run by a backtracking virtual machine — all of
it Polyglot. That is the point: `std:re` is also the worked example of what
the language can express without leaning on Python's `re`.

Supported syntax (v0.5):

literal characters      abc
concatenation           ab
alternative             a|b
repetition              a*   a+   a?      (greedy)
lazy repetition         a*?  a+?  a??
counted repetition      a{3}  a{2,4}  a{2,}  a{2,4}?
grouping and capture    (ab)  the group's text is kept
plain grouping          (?:ab)          no capture slot
named group             (?P<name>ab)    a number plus a name
backreference           \1   (?P=name)   the text captured earlier
any character           a.c  (matches a newline too — see the flag note)
character classes       [abc]  [a-z]  [^0-9]  [a-c0-9_]  (ranges, negation)
shorthand classes       \d \w \s   \D \W \S
anchors                 ^    $   start and end of the subject
word boundary           \b   \B   a position test, zero-width
lookahead               (?=ab)  (?!ab)       zero-width
lookbehind              (?<=ab) (?<!ab)      zero-width, fixed width only
comments                (?# ... )            skipped by the tokenizer
escapes                 \( \) \| \* \+ \? \. \\ \[ \] \^ \$ \-
flags                   i (case-insensitive), m (^/$ at line boundaries),
x (layout and # comments)

`s` is not a flag here: `.` already matches every character, including a
newline, so "everything" is the default rather than something to opt into.

Still absent (docs/skipped-items.md): POSIX classes, `\p{…}` properties,
variable-width lookbehind, and case folding outside ASCII.

The engine is a backtracking VM over a Thompson-style program. `split` pushes
one branch onto an explicit stack and follows the other, so `*`/`+`/`?` read
in preference order, and the loop is iterative: a long subject cannot exhaust
the host's recursion limit, and a step budget turns a pattern that never makes
progress into an error instead of a hang. The budget is spent per *operation*
— one `find_all`, `split`, `sub` or search call — not per starting position,
so a scan cannot turn one budget into `len(text)` budgets.

One machine runs a whole scan (the character vector and the program are
copied once per operation, not once per position); a subject of n characters
would otherwise copy the program n times.

## Public API

- `Match` (struct)
- `Regex` (struct)
- `escape` (fn)
- `is_valid` (fn)
- `flag_none` (fn)
- `flag_case_insensitive` (fn)
- `flag_multiline` (fn)
- `flag_ignore_whitespace` (fn)
- `compile_with_budget` (fn)
- `compile_with_flags` (fn)
- `compile_with` (fn)
- `compile` (fn)
- `error_kind` (fn)
- `is_valid_with` (fn)
- `ReCache` (struct)

This page is generated from the `.poly` source; run `polyglot doc --stdlib` to refresh it.
