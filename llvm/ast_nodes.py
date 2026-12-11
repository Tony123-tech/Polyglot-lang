from dataclasses import dataclass


# Every node carries the 1-based line/column of the token that starts it, so
# diagnostics can point at source. Hand-built nodes may leave both at 0.
@dataclass
class Program:
    structs: list["StructDef"]
    functions: list["FnDef"]


@dataclass
class StructDef:
    name: str
    fields: list[tuple[str, str]]
    line: int = 0
    col: int = 0


@dataclass
class FnDef:
    name: str
    params: list[tuple[str, str]]
    ret_type: str
    body: list["Stmt"]
    line: int = 0
    col: int = 0


@dataclass
class Let:
    name: str
    type_name: str
    init: "Expr"
    line: int = 0
    col: int = 0


@dataclass
class Assign:
    name: str
    value: "Expr"
    line: int = 0
    col: int = 0


@dataclass
class Return:
    expr: "Expr"
    line: int = 0
    col: int = 0


@dataclass
class If:
    cond: "Expr"
    then_body: list["Stmt"]
    else_body: list["Stmt"] | None
    line: int = 0
    col: int = 0


@dataclass
class While:
    cond: "Expr"
    body: list["Stmt"]
    line: int = 0
    col: int = 0


@dataclass
class BinOp:
    op: str
    left: "Expr"
    right: "Expr"
    line: int = 0
    col: int = 0


@dataclass
class IntLit:
    value: int
    line: int = 0
    col: int = 0


@dataclass
class Var:
    name: str
    line: int = 0
    col: int = 0


@dataclass
class Call:
    callee: str
    args: list["Expr"]
    line: int = 0
    col: int = 0


@dataclass
class StructInit:
    struct_name: str
    fields: list[tuple[str, "Expr"]]
    line: int = 0
    col: int = 0


@dataclass
class FieldAccess:
    target: "Expr"
    field: str
    line: int = 0
    col: int = 0


@dataclass
class FieldAssign:
    var_name: str
    field_name: str
    value: "Expr"
    line: int = 0
    col: int = 0


Expr = BinOp | IntLit | Var | Call | StructInit | FieldAccess
Stmt = Let | Assign | Return | If | While | FieldAssign
