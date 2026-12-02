"""Print the AST as Luau source."""
import math
import re

from nodes import (Assign, BinOp, Bool, Break, Call, CallStmt, Comment, Continue, Function, GenFor, Global, Goto,
                   If, IfExpr, Index, Paren, Label, Local, LocalFunction, Name, Nil, Number, NumFor, Repeat, Return,
                   String, Table, UnOp, Vararg, While)

KEYWORDS = set("and break do else elseif end false for function if in local nil not or repeat return then true "
               "until while continue".split())
_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")
_PREC = {"or": 1, "and": 2, "<": 3, ">": 3, "<=": 3, ">=": 3, "~=": 3, "==": 3, "..": 4, "+": 5, "-": 5,
         "*": 6, "/": 6, "//": 6, "%": 6, "^": 8}
_UNARY = 7
_ATOM = 9
_ESC = {0x5C: "\\\\", 0x22: '\\"', 0x0A: "\\n", 0x0D: "\\r", 0x09: "\\t"}


def is_ident(s: bytes | str) -> bool:
    if isinstance(s, bytes):
        try:
            s = s.decode("ascii")
        except UnicodeDecodeError:
            return False
    return bool(_IDENT.match(s)) and s not in KEYWORDS


def quote(b: bytes) -> str:
    out, i = ['"'], 0
    while i < len(b):
        c = b[i]
        if c in _ESC:
            out.append(_ESC[c])
        elif 0x20 <= c < 0x7F:
            out.append(chr(c))
        elif c >= 0x80:
            # keep valid UTF-8 sequences readable, escape stray bytes
            n = 2 if 0xC2 <= c <= 0xDF else 3 if 0xE0 <= c <= 0xEF else 4 if 0xF0 <= c <= 0xF4 else 0
            try:
                out.append(b[i:i + n].decode("utf-8") if n else "")
                if n:
                    i += n
                    continue
            except UnicodeDecodeError:
                pass
            out.append(f"\\{c:03d}")
        else:
            out.append(f"\\{c:03d}")
        i += 1
    out.append('"')
    return "".join(out)


def _num(v: float) -> tuple:
    if math.isnan(v):
        return "0 / 0", 6
    if math.isinf(v):
        return ("math.huge", _ATOM) if v > 0 else ("-math.huge", _UNARY)
    if v.is_integer() and abs(v) < 2 ** 53:
        s = str(int(v)) if not (v == 0 and math.copysign(1, v) < 0) else "-0"
    else:
        s = repr(v)
    return s, (_UNARY if s.startswith("-") else _ATOM)


def _prefix(e, ind: int) -> str:
    """Expression used as a call/index base."""
    s, p = _expr(e, ind)
    if isinstance(e, (Name, Global, Index, Call, Paren)):
        return s
    return f"({s})"


def _expr(e, ind: int) -> tuple:
    """Return (text, precedence)."""
    if isinstance(e, Nil):
        return "nil", _ATOM
    if isinstance(e, Bool):
        return ("true" if e.v else "false"), _ATOM
    if isinstance(e, Number):
        return _num(e.v)
    if isinstance(e, String):
        return quote(e.v), _ATOM
    if isinstance(e, Vararg):
        return "...", _ATOM
    if isinstance(e, (Name, Global)):
        return e.id, _ATOM
    if isinstance(e, Index):
        base = _prefix(e.obj, ind)
        if isinstance(e.key, String) and is_ident(e.key.v):
            return f"{base}.{e.key.v.decode()}", _ATOM
        return f"{base}[{_expr(e.key, ind)[0]}]", _ATOM
    if isinstance(e, Call):
        args = ", ".join(_expr(x, ind)[0] for x in e.args)
        if e.method:
            return f"{_prefix(e.fn, ind)}:{e.method}({args})", _ATOM
        return f"{_prefix(e.fn, ind)}({args})", _ATOM
    if isinstance(e, Function):
        return _function("function", e, ind), _ATOM
    if isinstance(e, Table):
        items = [_expr(x, ind)[0] for x in e.array]
        for k, v in e.hash:
            key = k.v.decode() if isinstance(k, String) and is_ident(k.v) else f"[{_expr(k, ind)[0]}]"
            items.append(f"{key} = {_expr(v, ind)[0]}")
        return "{" + ", ".join(items) + "}", _ATOM
    if isinstance(e, UnOp):
        s, p = _expr(e.x, ind)
        if p < _UNARY:
            s = f"({s})"
        if e.op == "not":
            return f"not {s}", _UNARY
        if e.op == "-" and s.startswith("-"):
            return f"- {s}", _UNARY
        return f"{e.op}{s}", _UNARY
    if isinstance(e, BinOp):
        p = _PREC[e.op]
        right_assoc = e.op in ("..", "^")
        ls, lp = _expr(e.l, ind)
        rs, rp = _expr(e.r, ind)
        if lp < p or (lp == p and right_assoc):
            ls = f"({ls})"
        if rp < p or (rp == p and not right_assoc):
            rs = f"({rs})"
        return f"{ls} {e.op} {rs}", p
    if isinstance(e, Paren):
        return f"({_expr(e.x, ind)[0]})", _ATOM
    if isinstance(e, IfExpr):
        return f"if {_expr(e.cond, ind)[0]} then {_expr(e.a, ind)[0]} else {_expr(e.b, ind)[0]}", 0
    raise TypeError(f"cannot emit expression {type(e).__name__}")


def _function(head: str, f: Function, ind: int) -> str:
    params = list(f.params) + (["..."] if f.vararg else [])
    body = emit_block(f.body, ind + 1)
    return f"{head}({', '.join(params)})\n{body}{chr(9) * ind}end"


def emit_expr(e, indent: int = 0) -> str:
    return _expr(e, indent)[0]


def _stmt(s, ind: int) -> list:
    t = "\t" * ind
    x = lambda e: _expr(e, ind)[0]  # noqa: E731
    if isinstance(s, Local):
        rhs = f" = {', '.join(x(v) for v in s.values)}" if s.values else ""
        return [f"{t}local {', '.join(s.names)}{rhs}"]
    if isinstance(s, LocalFunction):
        return [t + _function(f"local function {s.name}", s.fn, ind)]
    if isinstance(s, Assign):
        return [f"{t}{', '.join(x(v) for v in s.targets)} = {', '.join(x(v) for v in s.values)}"]
    if isinstance(s, CallStmt):
        return [t + x(s.call)]
    if isinstance(s, Return):
        return [f"{t}return" + (" " + ", ".join(x(v) for v in s.values) if s.values else "")]
    if isinstance(s, If):
        out, head = [], "if"
        while True:
            out.append(f"{t}{head} {x(s.cond)} then")
            out.append(emit_block(s.then, ind + 1).rstrip("\n"))
            if len(s.orelse) == 1 and isinstance(s.orelse[0], If):
                s, head = s.orelse[0], "elseif"
                continue
            if s.orelse:
                out.append(f"{t}else")
                out.append(emit_block(s.orelse, ind + 1).rstrip("\n"))
            out.append(f"{t}end")
            return [line for line in out if line != ""]
    if isinstance(s, While):
        return [f"{t}while {x(s.cond)} do", emit_block(s.body, ind + 1).rstrip("\n"), f"{t}end"]
    if isinstance(s, Repeat):
        return [f"{t}repeat", emit_block(s.body, ind + 1).rstrip("\n"), f"{t}until {_expr(s.cond, ind + 1)[0]}"]
    if isinstance(s, NumFor):
        step = f", {x(s.step)}" if s.step is not None else ""
        return [f"{t}for {s.var} = {x(s.start)}, {x(s.stop)}{step} do", emit_block(s.body, ind + 1).rstrip("\n"),
                f"{t}end"]
    if isinstance(s, GenFor):
        return [f"{t}for {', '.join(s.vars)} in {', '.join(x(v) for v in s.iters)} do",
                emit_block(s.body, ind + 1).rstrip("\n"), f"{t}end"]
    if isinstance(s, Break):
        return [f"{t}break"]
    if isinstance(s, Continue):
        return [f"{t}continue"]
    if isinstance(s, Label):
        return [f"{t}-- ::{s.name}::"]
    if isinstance(s, Goto):
        return [f"{t}-- goto {s.name}"]
    if isinstance(s, Comment):
        if "\n" in s.text:
            eq = "=" * 1
            while f"]{eq}]" in s.text:
                eq += "="
            return [f"{t}--[{eq}[\n{s.text}\n]{eq}]"]
        return [f"{t}-- {s.text}"]
    raise TypeError(f"cannot emit statement {type(s).__name__}")


def emit_block(stmts: list, indent: int = 0) -> str:
    lines = []
    for k, s in enumerate(stmts):
        if isinstance(s, (Return, Break, Continue)) and any(
                not isinstance(t, (Comment, Label, Goto)) for t in stmts[k + 1:]):
            # Luau only allows return/break/continue as the last statement of a block
            t = "\t" * indent
            lines += [f"{t}do", *_stmt(s, indent + 1), f"{t}end"]
            continue
        out = [line for line in _stmt(s, indent) if line != ""]
        # a statement starting with "(" would be read as call arguments for the previous line
        if out and lines and out[0].lstrip("\t").startswith("("):
            out[0] = out[0].replace("(", ";(", 1)
        lines.extend(out)
    return "".join(line + "\n" for line in lines)
