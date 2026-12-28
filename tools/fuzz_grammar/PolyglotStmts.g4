grammar PolyglotStmts;

program
    : statement+
    ;

statement
    : assign
    | assign
    | compoundAssign
    | letShadow
    | letShadow
    | print
    | ifStmt
    | forStmt
    | forStmt
    | whileStmt
    | whileStmt
    | whileLetStmt
    | optionMatch
    | methodCallStmt
    | methodCallStmt
    | enumStmt
    | chainStmt
    | tryStmt
    ;

assign
    : NAME ' = ' expr ';' NL
    ;

compoundAssign
    : NAME (' += ' | ' -= ' | ' *= ') factor ';' NL
    ;

letShadow
    : 'let ' NAME ': i64 = ' expr ';' NL
    | 'let mut ' NAME ' = ' expr ';' NL
    ;

print
    : 'println!(\"{}\", ' expr ');' NL
    ;

ifStmt
    : 'if ' condition ' {' NL block '}' (' else {' NL block '}')? NL
    ;

forStmt
    : 'for _i in 0..3 {' NL block '}' NL
    ;

whileStmt
    : 'while ' condition ' {' NL block '}' NL
    ;

whileLetStmt
    : 'while let Some(' NAME ') = ' NAME '.pop() {' NL block '}' NL
    ;

optionMatch
    : 'let _opt: Option<i64> = if ' condition ' { Some(' expr ') } else { None };' NL
      'acc = match _opt { Some(v) => v + acc, None => acc - 1 };' NL
    ;

methodCallStmt
    : NAME '.' NAME '(' (expr (',' expr)*)? ')' ';' NL
    ;

enumStmt
    : 'enum E { A(i64), B }' NL
      'let _e = E::A(' expr ');' NL
    ;

chainStmt
    : 'let _c = ' NAME '?.' NAME '();' NL
    ;

tryStmt
    : 'let _t = ' expr '?;' NL
    ;

block
    : statement*
    ;

condition
    : expr (' < ' | ' <= ' | ' > ' | ' >= ' | ' == ' | ' != ') expr
    ;

expr
    : term ((' + ' | ' - ') term)* ('?')?
    ;

term
    : factor ((' * ' | ' / ' | ' % ') divisor)*
    ;

factor
    : NUMBER
    | NAME
    | '(' expr ')'
    | NAME '.' NAME '(' (expr (',' expr)*)? ')'
    | NAME '.' NAME '(' (expr (',' expr)*)? ')' '.' NAME '(' (expr (',' expr)*)? ')'
    ;

divisor
    : NONZERO
    ;

NAME
    : 'a'
    | 'b'
    | 'acc'
    | 'v'
    | 's'
    ;

NUMBER
    : '-'? [1-9] [0-9]*
    | '0'
    ;

NONZERO
    : '-'? [1-9] [0-9]?
    ;

NL
    : '\n'
    ;
"