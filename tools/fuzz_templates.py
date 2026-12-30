"""Minimal Polyglot snippets keyed by lowering coverage label.

Every label ``tools.fuzz_cache.discover_targets`` reports has one entry here,
so an external generator no longer needs to keep its own label-to-snippet map
in sync with the compiler.  A template is a small, valid program that aims at
one label; callers render it, then check it with ``fast_fuzz --single-coverage``
before trusting the hit.
"""

from __future__ import annotations

from collections.abc import Iterable

_PLAIN = "fn main() -> i64 {\n    1\n}\n"
_IF = "fn main() -> i64 {\n    if 1 > 0 { 2 } else { 3 }\n}\n"
_IF_LET = (
    "fn main() -> i64 {\n"
    "    let v = Some(5);\n"
    "    if let Some(x) = v { x + 1 } else { 0 }\n"
    "}\n"
)
_MATCH = (
    "fn main() -> i64 {\n"
    "    let n = 2;\n"
    "    match n { 1 => 10, 1..=9 => 20, _ => 30 }\n"
    "}\n"
)
_ENUM = (
    "enum Shape { Circle(i64), Empty }\n\n"
    "fn area(s: Shape) -> i64 {\n"
    "    match s { Shape::Circle(r) => r, Shape::Empty => 0 }\n"
    "}\n\n"
    "fn main() -> i64 {\n    area(Shape::Circle(2)) + area(Shape::Empty)\n}\n"
)
_LOOP = (
    "fn main() -> i64 {\n"
    "    let mut t = 0;\n"
    "    for i in 0..3 { t = t + i; }\n"
    "    t\n"
    "}\n"
)
_WHILE = (
    "fn main() -> i64 {\n    let mut i = 0;\n    while i < 3 { i = i + 1; }\n    i\n}\n"
)
_LOOP_BREAK = (
    "fn main() -> i64 {\n"
    "    let mut i = 0;\n"
    "    loop { i = i + 1; if i > 2 { break; } }\n"
    "    i\n"
    "}\n"
)
_WHILE_LET = (
    "fn main() -> i64 {\n"
    "    let mut v = [1, 2, 3];\n"
    "    let mut t = 0;\n"
    "    while let Some(x) = v.pop() { t = t + x; }\n"
    "    t\n"
    "}\n"
)
_LOOP_EXPR = (
    "fn f() {\n    (loop { break; })\n}\n\nfn main() -> i64 {\n    f();\n    0\n}\n"
)
_FOR_EXPR = (
    "fn f() {\n    (for i in 0..1 { })\n}\n\nfn main() -> i64 {\n    f();\n    0\n}\n"
)
_WHILE_EXPR = (
    "fn f() {\n    (while false { })\n}\n\nfn main() -> i64 {\n    f();\n    0\n}\n"
)
_WHILELET_EXPR = (
    "fn f() {\n"
    "    let mut v = [1, 2];\n"
    "    (while let Some(x) = v.pop() { })\n"
    "}\n\n"
    "fn main() -> i64 {\n"
    "    f();\n"
    "    0\n"
    "}\n"
)

_STRUCT = (
    "struct Point { x: i64, y: i64 }\n\n"
    "fn main() -> i64 {\n"
    "    let p = Point { x: 1, y: 2 };\n"
    "    let q = p with { x: 3 };\n"
    "    p.x + q.y\n"
    "}\n"
)
_OPTION = (
    "fn maybe(flag: bool) -> Option<i64> {\n"
    "    if flag { Some(4) } else { None }\n"
    "}\n\n"
    "fn main() -> i64 {\n"
    "    let a = maybe(true);\n"
    "    let b = maybe(false);\n"
    "    a.unwrap_or(0) + b.unwrap_or(1)\n"
    "}\n"
)
_RESULT = (
    "fn pos(x: i64) -> Result<i64, i64> {\n"
    "    if x > 0 { Ok(x) } else { Err(0 - x) }\n"
    "}\n\n"
    "fn add(x: i64) -> Result<i64, i64> {\n"
    "    let y = pos(x)?;\n"
    "    Ok(y + 1)\n"
    "}\n\n"
    "fn main() -> i64 {\n    add(2).unwrap() + add(-1).unwrap_or(0)\n}\n"
)
_CHAIN = (
    "struct Box { v: i64 }\n\n"
    "impl Box { fn doubled(self) -> i64 { self.v * 2 } }\n\n"
    "fn mk(flag: bool) -> Option<Box> {\n"
    "    if flag { Some(Box { v: 7 }) } else { None }\n"
    "}\n\n"
    "fn main() -> i64 {\n"
    "    let a = mk(true);\n"
    "    let b = mk(false);\n"
    "    a?.doubled().unwrap_or(0) + b?.doubled().unwrap_or(1)\n"
    "}\n"
)
_VEC = (
    "fn main() -> i64 {\n"
    "    let mut v = [1, 2, 3];\n"
    "    v.push(4);\n"
    "    let n = v.len() as i64;\n"
    "    v[0] + n\n"
    "}\n"
)
_STR = (
    "fn main() -> i64 {\n"
    '    let s = "hello";\n'
    "    let u = s.to_upper();\n"
    '    println!("{} {}", u, s.len());\n'
    "    s.len() as i64\n"
    "}\n"
)
_DEFER = (
    "exception Bad { code: i64 }\n\n"
    "fn risky(n: i64) -> i64 {\n"
    "    if n < 0 { raise Bad { code: 0 - n }; }\n"
    "    n\n"
    "}\n\n"
    "fn main() -> i64 {\n"
    "    let mut t = 0;\n"
    "    defer { t = t + 1; }\n"
    "    catch {\n"
    "        t = t + risky(3);\n"
    "        t = t + risky(-2);\n"
    "    } handle e: Bad {\n"
    "        t = t + e.code;\n"
    "    }\n"
    "    t\n"
    "}\n"
)
_ERRDEFER = 'fn main() -> i64 {\n    errdefer { println!("failed"); }\n    0\n}\n'
_GENERATOR = (
    "fn leaf(n: i64) -> Iterator<i64> {\n"
    "    let mut i: i64 = 0;\n"
    "    while i < n {\n"
    "        yield i * 2;\n"
    "        i = i + 1;\n"
    "    }\n"
    "}\n\n"
    "fn relay(n: i64) -> Iterator<i64> {\n"
    "    yield 100;\n"
    "    yield from leaf(n);\n"
    "}\n\n"
    "fn main() -> i64 {\n"
    "    let mut total: i64 = 0;\n"
    "    for v in relay(2) { total = total + v; }\n"
    "    total\n"
    "}\n"
)
_PATTERNS = (
    "struct Point { x: i64, y: i64 }\n\n"
    "fn main() -> i64 {\n"
    "    let x = 2;\n"
    "    let y @ 2 = x;\n"
    "    let &z = y;\n"
    "    let box w = z;\n"
    "    let v = [1, 2, 3];\n"
    "    let first = match v { [a, ..] => a };\n"
    "    let mac = match x { m!(q) => 1, _ => 2 };\n"
    "    let p = Point { x: 1, y: 2 };\n"
    "    let Point { x: sx, y: sy } = p;\n"
    '    let (t1, t2) = (1, "ok");\n'
    "    first + mac + sx + sy + t1\n"
    "}\n"
)
_TRAIT = (
    "trait T { fn f(&self) -> i64; }\n"
    "struct S { v: i64 }\n"
    "impl T for S { fn f(&self) -> i64 { self.v } }\n\n"
    "fn main() -> i64 {\n"
    "    let s = S { v: 2 };\n"
    "    s.f()\n"
    "}\n"
)
_ITEMS = (
    "use math::extra as m;\n"
    "type Num = i64;\n"
    "import helpers;\n"
    'include!("x.poly");\n'
    "mod inner { fn f() -> i64 { 1 } }\n"
    "const K: i64 = 3;\n\n"
    "fn main() -> i64 {\n    0\n}\n"
)
_UNION = (
    "union Bits { a: i64, b: i64 }\n\n"
    "fn main() -> i64 {\n"
    '    defer { println!("frame"); }\n'
    "    0\n"
    "}\n"
)
_ASYNC = (
    "async fn work() -> i64 {\n    7\n}\n\n"
    "fn main() -> i64 {\n    let x = await work();\n    x\n}\n"
)
_TRY_BLOCK = "fn main() -> i64 {\n    let x = 1;\n    let y = try { x };\n    y\n}\n"
_CAST = "fn main() -> i64 {\n    let x = 1.5;\n    x as i64\n}\n"
_CFG = (
    "fn main() -> i64 {\n"
    "    let mut t = 0;\n"
    "    if 1 > 0 { t = t + 2; } else { t = t + 3; }\n"
    "    for i in 0..3 { t = t + i; }\n"
    "    let mut j = 0;\n"
    "    while j < 3 { j = j + 1; }\n"
    "    let mut v = [1, 2, 3];\n"
    "    while let Some(x) = v.pop() { t = t + x; }\n"
    "    let mut k = 0;\n"
    "    loop { k = k + 1; if k > 2 { break; } }\n"
    "    t + j + k\n"
    "}\n"
)
_LITERALS = (
    "fn main() -> i64 {\n"
    "    let b = true;\n"
    "    let c = 'x';\n"
    '    let raw = b"hi";\n'
    "    let buf = [0; 4];\n"
    "    let t = (1, 2);\n"
    "    if b { 1 } else { 0 }\n"
    "}\n"
)
_CLOSURE = (
    "fn main() -> i64 {\n"
    "    let f = |x: i64| x + 1;\n"
    "    let v = [1, 2];\n"
    "    let g = &.len;\n"
    "    f(1) + (v.len() as i64)\n"
    "}\n"
)
_COMPOUND = (
    "fn main() -> i64 {\n"
    "    let mut x = 1;\n"
    "    x += 1;\n"
    "    let mut arr = [1, 2, 3];\n"
    "    arr[1] -= 2;\n"
    "    x + arr[1]\n"
    "}\n"
)
_BRANCH = (
    "fn main() -> i64 {\n    let x = { 1 };\n    if x > 0 { x } else { 0 - x }\n}\n"
)
_CALL = (
    "fn add(a: i64, b: i64) -> i64 {\n    a + b\n}\n\n"
    "fn main() -> i64 {\n    add(1, 2)\n}\n"
)
_INDEX = "fn main() -> i64 {\n    let v = [1, 2, 3];\n    v[0]\n}\n"
_OR_STRUCT = (
    "struct Point { x: i64, y: i64 }\n\n"
    "fn main() -> i64 {\n"
    "    let val = 2;\n"
    "    let r = match val { 1 | 2 => 10, _ => 0 };\n"
    "    let p = Point { x: 1, y: 2 };\n"
    "    let Point { x, y } = p;\n"
    "    r + x + y\n"
    "}\n"
)

#: One minimal snippet per discovered coverage label.  The keys are the exact
#: identifiers from ``fuzz_cache.discover_targets``.
LABEL_TEMPLATES: dict[str, str] = {
    # --- C99 lane ---------------------------------------------------------
    "c99:block_stmts": _CFG,
    "c99:block_to_lines": _CFG,
    "c99:branch_value": _BRANCH,
    "c99:c_type": _STRUCT,
    "c99:chain_body": _CHAIN,
    "c99:chain_result_type": _CHAIN,
    "c99:const": "const K: i64 = 3;\n\nfn main() -> i64 {\n    K\n}\n",
    "c99:enum_decls": _ENUM,
    "c99:enum_literal": _ENUM,
    "c99:enum_payload": _ENUM,
    "c99:enum_variant": _ENUM,
    "c99:expr_binary": _BRANCH,
    "c99:expr_block": _BRANCH,
    "c99:expr_call": _CALL,
    "c99:expr_chain": _CHAIN,
    "c99:expr_for": _FOR_EXPR,
    "c99:expr_if": _IF,
    "c99:expr_iflet": _IF_LET,
    "c99:expr_loop": _LOOP_EXPR,
    "c99:expr_macro": _STR,
    "c99:expr_match": _MATCH,
    "c99:expr_method": _VEC,
    "c99:expr_try": _RESULT,
    "c99:expr_update": _STRUCT,
    "c99:expr_while": _WHILE_EXPR,
    "c99:expr_while_let": _WHILELET_EXPR,
    "c99:function": _CALL,
    "c99:method": _CHAIN,
    "c99:method_type": _CHAIN,
    "c99:option_decls": _OPTION,
    "c99:params": _CALL,
    "c99:payload_name": _ENUM,
    "c99:printf": _STR,
    "c99:printf_value": _STR,
    "c99:result_decls": _RESULT,
    "c99:stmt_if": _IF,
    "c99:stmt_let": _BRANCH,
    "c99:stmt_loop": _LOOP_BREAK,
    "c99:struct_decls": _STRUCT,
    "c99:value": _CAST,
    "c99:vec_decls": _VEC,
    "c99:vec_method": _VEC,
    "c99:vec_typedefs": _VEC,
    "c99:wrap": _OPTION,
    "c99:wrap_to": _OPTION,
    "c99:wrapped": _OPTION,
    # --- IR nodes ---------------------------------------------------------
    "ir:Arm": _MATCH,
    "ir:Block": _CFG,
    "ir:EArray": _VEC,
    "ir:EAssign": _COMPOUND,
    "ir:EAwait": _ASYNC,
    "ir:EBinary": _BRANCH,
    "ir:EBlock": _BRANCH,
    "ir:EBool": _LITERALS,
    "ir:EBreak": _LOOP_BREAK,
    "ir:EBytes": _LITERALS,
    "ir:ECall": _CALL,
    "ir:ECast": _CAST,
    "ir:EChar": _LITERALS,
    "ir:EClosure": _CLOSURE,
    "ir:ECompoundAssign": _COMPOUND,
    "ir:EContinue": _LOOP_BREAK,
    "ir:EErr": _RESULT,
    "ir:EField": _STRUCT,
    "ir:EFloat": _CAST,
    "ir:EFor": _LOOP,
    "ir:EIf": _IF,
    "ir:EIfLet": _IF_LET,
    "ir:EIndex": _INDEX,
    "ir:EInt": _PLAIN,
    "ir:ELoop": _LOOP_BREAK,
    "ir:EMacro": _STR,
    "ir:EMatch": _MATCH,
    "ir:EMethod": _VEC,
    "ir:ENone": _OPTION,
    "ir:EOk": _RESULT,
    "ir:EOptChain": _CHAIN,
    "ir:EPath": _ENUM,
    "ir:ERaise": _DEFER,
    "ir:ERange": _LOOP,
    "ir:ERepeat": _LITERALS,
    "ir:EReturn": "fn f(x: i64) -> i64 {\n    return x;\n}\n\nfn main() -> i64 {\n    f(1)\n}\n",
    "ir:ESome": _OPTION,
    "ir:EStr": _STR,
    "ir:EStructInit": _STRUCT,
    "ir:EStructUpdate": _STRUCT,
    "ir:ETryOp": _RESULT,
    "ir:ETuple": _LITERALS,
    "ir:EUnary": "fn main() -> i64 {\n    let x = 1;\n    0 - x\n}\n",
    "ir:EUnsupported": _TRY_BLOCK,
    "ir:EVar": _BRANCH,
    "ir:EWhile": _WHILE,
    "ir:EWhileLet": _WHILE_LET,
    "ir:EYield": _GENERATOR,
    "ir:EYieldFrom": _GENERATOR,
    "ir:Expr": _PLAIN,
    "ir:IConst": "const K: i64 = 3;\n\nfn main() -> i64 {\n    K\n}\n",
    "ir:IEnum": _ENUM,
    "ir:IError": _DEFER,
    "ir:IFn": _CALL,
    "ir:IImpl": _TRAIT,
    "ir:IImport": _ITEMS,
    "ir:IInclude": _ITEMS,
    "ir:IMod": _ITEMS,
    "ir:IStruct": _STRUCT,
    "ir:ITrait": _TRAIT,
    "ir:ITypeAlias": _ITEMS,
    "ir:IUnion": _UNION,
    "ir:IUnit": "unit ms;\n\nfn main() -> i64 {\n    0\n}\n",
    "ir:IUse": _ITEMS,
    "ir:Item": _PLAIN,
    "ir:Loc": _PLAIN,
    "ir:Module": _PLAIN,
    "ir:Node": _PLAIN,
    "ir:PBind": _PATTERNS,
    "ir:PBox": _PATTERNS,
    "ir:PEnum": _ENUM,
    "ir:PIdent": _MATCH,
    "ir:PLit": _MATCH,
    "ir:PMacro": _PATTERNS,
    "ir:POr": _OR_STRUCT,
    "ir:PPath": _ENUM,
    "ir:PRange": _MATCH,
    "ir:PRef": _PATTERNS,
    "ir:PRest": _PATTERNS,
    "ir:PSlice": _PATTERNS,
    "ir:PStruct": _OR_STRUCT,
    "ir:PTuple": _PATTERNS,
    "ir:PWild": _MATCH,
    "ir:Param": _CALL,
    "ir:Pat": _PLAIN,
    "ir:SCatch": _DEFER,
    "ir:SDefer": _DEFER,
    "ir:SErrDefer": _ERRDEFER,
    "ir:SExpr": _BRANCH,
    "ir:SGuardBind": (
        "fn pick(flag: bool) -> Option<i64> {\n"
        "    if flag { Some(4) } else { None }\n"
        "}\n\n"
        "fn main() -> i64 {\n"
        "    let a = pick(true);\n"
        "    guard let Some(x) = a else { return 0; };\n"
        "    x\n"
        "}\n"
    ),
    "ir:SGuardCheck": (
        "fn main() -> i64 {\n    guard 1 > 0 else { return 0; };\n    1\n}\n"
    ),
    "ir:SItem": "fn main() -> i64 {\n    use math;\n    0\n}\n",
    "ir:SLet": _BRANCH,
    "ir:Stmt": _PLAIN,
    "ir:TypeText": _CALL,
    # --- Python lane ------------------------------------------------------
    "python:block_body": _CFG,
    "python:block_stmts": _CFG,
    "python:block_suite": _CFG,
    "python:branch_value": _BRANCH,
    "python:expr_binary": _BRANCH,
    "python:expr_break": _LOOP_BREAK,
    "python:expr_call": _CALL,
    "python:expr_chain": _CHAIN,
    "python:expr_closure": _CLOSURE,
    "python:expr_continue": _LOOP_BREAK,
    "python:expr_for": _LOOP,
    "python:expr_if": _IF,
    "python:expr_iflet": _IF_LET,
    "python:expr_loop": _LOOP_BREAK,
    "python:expr_macro": _STR,
    "python:expr_match": _MATCH,
    "python:expr_method": _VEC,
    "python:expr_while": _WHILE,
    "python:expr_while_let": _WHILE_LET,
    "python:function": _CALL,
    "python:pattern_bind": _PATTERNS,
    "python:pattern_names": _PATTERNS,
    "python:stmt_catch": _DEFER,
    "python:stmt_expr": _BRANCH,
    "python:stmt_guard_bind": (
        "fn pick(flag: bool) -> Option<i64> {\n"
        "    if flag { Some(4) } else { None }\n"
        "}\n\n"
        "fn main() -> i64 {\n"
        "    let a = pick(true);\n"
        "    guard let Some(x) = a else { return 0; };\n"
        "    x\n"
        "}\n"
    ),
    "python:stmt_let": _BRANCH,
    "python:wrap": _OPTION,
    "python:wrap_to": _OPTION,
    "python:wrapped": _OPTION,
    # --- Zig lane ---------------------------------------------------------
    "zig:block_stmts": _CFG,
    "zig:block_text": _CFG,
    "zig:block_value": _BRANCH,
    "zig:branch_lines": _IF,
    "zig:c_type": _STRUCT,
    "zig:chain_result_type": _CHAIN,
    "zig:chain_text": _CHAIN,
    "zig:const": "const K: i64 = 3;\n\nfn main() -> i64 {\n    K\n}\n",
    "zig:expr_binary": _BRANCH,
    "zig:expr_call": _CALL,
    "zig:expr_cast": _CAST,
    "zig:expr_chain": _CHAIN,
    "zig:expr_for": _LOOP,
    "zig:expr_if": _IF,
    "zig:expr_iflet": _IF_LET,
    "zig:expr_macro": _STR,
    "zig:expr_match": _MATCH,
    "zig:expr_method": _VEC,
    "zig:expr_statement": _BRANCH,
    "zig:expr_try": _RESULT,
    "zig:expr_while_let": _WHILE_LET,
    "zig:function": _CALL,
    "zig:method": _CHAIN,
    "zig:method_type": _CHAIN,
    "zig:pattern_test": _MATCH,
    "zig:payload_name": _ENUM,
    "zig:printf": _STR,
    "zig:printf_value": _STR,
    "zig:stmt_let": _BRANCH,
    "zig:struct_update": _STRUCT,
    "zig:struct_value": _STRUCT,
    "zig:value": _CAST,
    "zig:wrap": _OPTION,
    "zig:wrap_to": _OPTION,
    "zig:wrapped": _OPTION,
}


def template_for(label: str) -> str | None:
    """Return the minimal snippet for *label*, or ``None`` if unmapped."""
    return LABEL_TEMPLATES.get(label)


def templates_for(labels: Iterable[str]) -> dict[str, str]:
    """Return ``{label: snippet}`` for every mapped label in *labels*."""
    picked: dict[str, str] = {}
    for label in labels:
        source = LABEL_TEMPLATES.get(label)
        if source is not None:
            picked[label] = source
    return picked


def missing_templates(labels: Iterable[str]) -> dict[str, str]:
    """Templates for *labels* plus a list of labels that have none."""
    return templates_for(labels)


__all__ = [
    "LABEL_TEMPLATES",
    "missing_templates",
    "template_for",
    "templates_for",
]
