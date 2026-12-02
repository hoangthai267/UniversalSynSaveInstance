"""AST node types for decompiled Luau."""
from dataclasses import dataclass, field


# ---- expressions
@dataclass
class Nil:
    pass


@dataclass
class Bool:
    v: bool


@dataclass
class Number:
    v: float


@dataclass
class String:
    v: bytes


@dataclass
class Vararg:
    pass


@dataclass
class Name:
    id: str


@dataclass
class Global:
    id: str


@dataclass
class Index:
    obj: object
    key: object


@dataclass
class Call:
    fn: object
    args: list
    method: str | None = None


@dataclass
class Function:
    params: list
    vararg: bool
    body: list
    name: str | None = None
    upvals: list = field(default_factory=list)  # outer names the closure captures


@dataclass
class Table:
    array: list = field(default_factory=list)
    hash: list = field(default_factory=list)  # (key expr, value expr)


@dataclass
class BinOp:
    op: str
    l: object
    r: object


@dataclass
class UnOp:
    op: str
    x: object


@dataclass
class Paren:
    """Parenthesized expression; truncates a multi-value call or ... to one value."""
    x: object


@dataclass
class IfExpr:
    cond: object
    a: object
    b: object


# ---- statements
@dataclass
class Local:
    names: list
    values: list


@dataclass
class LocalFunction:
    name: str
    fn: Function


@dataclass
class Assign:
    targets: list
    values: list


@dataclass
class CallStmt:
    call: Call


@dataclass
class Return:
    values: list


@dataclass
class If:
    cond: object
    then: list
    orelse: list


@dataclass
class While:
    cond: object
    body: list


@dataclass
class Repeat:
    body: list
    cond: object


@dataclass
class NumFor:
    var: str
    start: object
    stop: object
    step: object
    body: list


@dataclass
class GenFor:
    vars: list
    iters: list
    body: list


@dataclass
class Break:
    pass


@dataclass
class Continue:
    pass


@dataclass
class Label:
    name: str


@dataclass
class Goto:
    name: str


@dataclass
class Comment:
    text: str
