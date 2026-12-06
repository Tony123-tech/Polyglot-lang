from dataclasses import dataclass


@dataclass
class Program:
    structs: list["StructDef"]
    functions: list["FnDef"]

@dataclass
class StructDef:
    name: str
    fields: list[tuple[str, str]]

@dataclass
class FnDef:
    name: str
    params: list[tuple[str, str]]
    ret_type: str
    body: list["Stmt"]

@dataclass
class Let:
    name: str
    type_name: str
    init: "Expr"

@dataclass
class Assign:
    name: str
    value: "Expr"

@dataclass
class Return:
    expr: "Expr"

@dataclass
class If:
    cond: "Expr"
    then_body: list["Stmt"]
    else_body: list["Stmt"] | None

@dataclass
class While:
    cond: "Expr"
    body: list["Stmt"]

@dataclass
class BinOp:
    op: str
    left: "Expr"
    right: "Expr"

@dataclass
class IntLit:
    value: int

@dataclass
class Var:
    name: str

@dataclass
class Call:
    callee: str
    args: list["Expr"]

@dataclass
class StructInit:
    struct_name: str
    fields: list[tuple[str, "Expr"]]

@dataclass
class FieldAccess:
    target: "Expr"
    field: str

@dataclass
class FieldAssign:
    var_name: str
    field_name: str
    value: "Expr"

Expr = BinOp | IntLit | Var | Call | StructInit | FieldAccess
Stmt = Let | Assign | Return | If | While | FieldAssign
