/*
 * The statement subset, for Grammarinator.
 *
 * Grammarinator generates from an ANTLR grammar and then prints the tree back
 * through the unparser, so this file is a *generator* spec, not a parser spec
 * of the whole language: it covers the statements that are worth fuzzing and
 * nothing else.  `tools/fuzz_engines.py grammarinator` wraps the output in a
 * fixed `main`, so the identifiers here are already declared, always have a
 * value, and never need a lifetime.
 *
 * Two rules are shaped by what happens when the generated program *runs*:
 *
 * - there is no `while`: a generated loop whose body does not move its
 *   condition is a hang, and a hang costs a wall clock timeout per case for no
 *   information;
 * - a divisor is `NONZERO`, and a divisor can only be that literal, because
 *   `x / 0` is a runtime panic, and two lanes that each panic with their own
 *   message are a false divergence.
 *
 * Nested `if` is bounded by the depth of `block`, not by the grammar: the
 * `statement*` inside a block can nest arbitrarily, which is what makes the
 * output interesting, and `-d/--max-depth` at generation time is the knob that
 * stops it.
 */
grammar PolyglotStmts;

program
    : statement+
    ;

statement
    : assign
    | print
    | ifStmt
    ;

assign
    : NAME ' = ' expr ';' NL
    ;

print
    : 'println!("{}", ' expr ');' NL
    ;

ifStmt
    : 'if ' condition ' {' NL block '}' NL
    ;

block
    : statement*
    ;

condition
    : expr ' < ' expr
    ;

expr
    : term ((' + ' | ' - ') term)*
    ;

term
    : factor ((' * ' | ' / ') divisor)*
    ;

factor
    : NUMBER
    | NAME
    | '(' expr ')'
    ;

divisor
    : NONZERO
    ;

NAME
    : 'a'
    | 'b'
    | 'acc'
    ;

// No leading zero: the lexer reads `079` as a decimal literal in one place and
// as a malformed octal-ish token in another, and a case that fails to parse
// teaches the campaign nothing.
NUMBER
    : '-'? [1-9] [0-9]*
    | '0'
    ;

NONZERO
    : [1-9] [0-9]?
    ;

NL
    : '\n'
    ;
