"""Rebuild structured control flow (if/elseif/else, short-circuit conditions) from lifted basic blocks."""
from dataclasses import dataclass, field

import cfg as cfgmod
import lift
from nodes import Assign, BinOp, Bool, If, Local, Name, Return, UnOp

_FLIP = {"==": "~=", "~=": "=="}
_BOOLISH = {"==", "~=", "<", "<=", ">", ">="}


@dataclass
class SBlock:
    id: int
    stmts: list
    cond: object  # condition for taking succs[1], or None
    succs: list = field(default_factory=list)
    preds: list = field(default_factory=list)


def _nots(e) -> int:
    return sum(1 for x in lift.walk(e) if isinstance(x, UnOp) and x.op == "not")


def negate(e):
    if isinstance(e, UnOp) and e.op == "not":
        return e.x
    if isinstance(e, BinOp) and e.op in _FLIP:
        return BinOp(_FLIP[e.op], e.l, e.r)
    if isinstance(e, Bool):
        return Bool(not e.v)
    if isinstance(e, BinOp) and e.op in ("and", "or"):
        # De Morgan, but only when it removes `not`s
        cand = BinOp("or" if e.op == "and" else "and", negate(e.l), negate(e.r))
        if _nots(cand) <= _nots(e):
            return cand
    return UnOp("not", e)


def _merge_conditions(blocks: list) -> None:
    """Fold chains of condition-only blocks into `and`/`or` conditions."""
    changed = True
    while changed:
        changed = False
        for x in blocks:
            if x.cond is None or len(x.succs) != 2:
                continue
            xf, xt = x.succs
            for y_id, y_is_taken in ((xf, False), (xt, True)):
                y = blocks[y_id]
                if y is x or y.cond is None or y.stmts or len(y.preds) != 1 or len(y.succs) != 2:
                    continue
                yf, yt = y.succs
                cx, cy = x.cond, y.cond
                if not y_is_taken and xt == yt:
                    new = (BinOp("or", cx, cy), [yf, yt])
                elif not y_is_taken and xt == yf:
                    new = (BinOp("and", negate(cx), cy), [yf, yt])
                elif y_is_taken and xf == yf:
                    new = (BinOp("and", cx, cy), [xf, yt])
                elif y_is_taken and xf == yt:
                    new = (BinOp("and", cx, negate(cy)), [xf, yf])
                else:
                    continue
                x.cond, x.succs = new[0], new[1]
                for s in (yf, yt):
                    blocks[s].preds = [p for p in blocks[s].preds if p != y.id]
                for s in x.succs:
                    if x.id not in blocks[s].preds:
                        blocks[s].preds.append(x.id)
                y.succs, y.preds, y.cond = [], [], None
                changed = True
                break


class _Structurer:
    def __init__(self, blocks: list):
        self.blocks = blocks
        self.idom, self.ipdom = cfgmod.compute_dominance(blocks)
        self.done = set()
        self.fallback = False

    def region(self, entry, stops: frozenset) -> list:
        out = []
        b = entry
        while b is not None and b not in stops:
            blk = self.blocks[b]
            if b in self.done:
                # small straight-line tails shared by two paths (value chains like `a and b or c`) are duplicated
                if blk.cond is None and len(blk.succs) <= 1 and len(blk.stmts) <= 4:
                    out.extend(blk.stmts)
                    b = blk.succs[0] if blk.succs else None
                    continue
                raise lift.LiftError(f"block {b} reached twice (unstructured flow)")
            self.done.add(b)
            out.extend(blk.stmts)
            succs = list(dict.fromkeys(blk.succs))
            if blk.cond is not None and len(succs) == 2:
                f, t = blk.succs
                join = self.ipdom.get(b)
                inner = stops | ({join} if join is not None else set())
                then_part = self.region(f, inner) if f != join else []
                else_part = self.region(t, inner) if t != join else []
                if not then_part and else_part:
                    then_part, else_part, cond = else_part, [], blk.cond
                else:
                    cond = negate(blk.cond)
                if (else_part and then_part and isinstance(then_part[-1], Return)
                        and not (len(else_part) == 1 and isinstance(else_part[0], If))):
                    out.append(If(cond, then_part, []))  # guard clause: no else needed after a return
                    out.extend(else_part)
                else:
                    out.append(If(cond, then_part, else_part))
                b = join
            elif succs:
                b = succs[0]
            else:
                b = None
        return out


def structure_function(ctx: "lift.FnCtx", lifted: dict) -> tuple:
    """Return (body statements, used_fallback)."""
    g = ctx.cfg
    blocks = []
    for blk in g.blocks:
        stmts, term = lifted[blk.id]
        if isinstance(term, tuple):
            raise lift.LiftError("loops are not supported yet")
        cond = term if len(blk.succs) == 2 else None
        blocks.append(SBlock(blk.id, list(stmts), cond, list(blk.succs), list(blk.preds)))
    _merge_conditions(blocks)
    s = _Structurer(blocks)
    body = s.region(g.entry, frozenset())
    return simplify(body), s.fallback


# ---- peephole clean-ups on the statement tree

def _deps(e) -> set:
    return {x.id for x in lift.walk(e) if isinstance(x, Name)}


def _single_assign(stmts: list, name: str):
    if len(stmts) == 1 and isinstance(stmts[0], Assign) and len(stmts[0].targets) == 1:
        t = stmts[0].targets[0]
        if isinstance(t, Name) and t.id == name and len(stmts[0].values) == 1:
            return stmts[0].values[0]
    return None


def _assigned(s):
    """(name, value, is_local) for `local v = x` or `v = x` with a single target."""
    if isinstance(s, Local) and len(s.names) == 1 and len(s.values) == 1:
        return s.names[0], s.values[0], True
    if isinstance(s, Assign) and len(s.targets) == 1 and isinstance(s.targets[0], Name) and len(s.values) == 1:
        return s.targets[0].id, s.values[0], False
    return None


def _rewrite(s, name: str, value):
    return Local([name], [value]) if isinstance(s, Local) else Assign([Name(name)], [value])


def simplify(stmts: list) -> list:
    for s in stmts:
        if isinstance(s, If):
            s.then, s.orelse = simplify(s.then), simplify(s.orelse)
        elif hasattr(s, "body") and isinstance(getattr(s, "body"), list):
            s.body = simplify(s.body)
    out = []
    for s in stmts:
        out.append(s)
        while _peephole(out):
            pass
    return _sink_declarations(out)


def _names_in(node) -> set:
    """Every Name id mentioned anywhere inside a statement or expression."""
    found, stack = set(), [node]
    while stack:
        x = stack.pop()
        if isinstance(x, Name):
            found.add(x.id)
        elif isinstance(x, list):
            stack.extend(x)
        elif isinstance(x, tuple):
            stack.extend(x)
        elif hasattr(x, "__dataclass_fields__"):
            stack.extend(getattr(x, f) for f in x.__dataclass_fields__)
    return found


def _sink_declarations(stmts: list) -> list:
    """`local v ... v = x` with no use of v in between  ->  `... local v = x`."""
    k = 0
    while k < len(stmts):
        s = stmts[k]
        if isinstance(s, Local) and not s.values:
            remaining = list(s.names)
            for name in list(s.names):
                for j in range(k + 1, len(stmts)):
                    t = stmts[j]
                    if name not in _names_in(t):
                        continue
                    pa = _assigned(t)
                    if pa and not pa[2] and pa[0] == name and name not in _deps(pa[1]):
                        stmts[j] = Local([name], [pa[1]])
                        remaining.remove(name)
                    break
            if not remaining:
                del stmts[k]
                continue
            stmts[k] = Local(remaining, [])
        k += 1
    return stmts


def _peephole(out: list) -> bool:
    if not out:
        return False
    last = out[-1]
    prev = out[-2] if len(out) >= 2 else None
    # if c then v = true else v = false end  ->  v = c
    if isinstance(last, If) and last.orelse:
        if (len(last.then) == 1 and len(last.orelse) == 1 and isinstance(last.then[0], Assign)
                and isinstance(last.orelse[0], Assign)):
            t, e = last.then[0], last.orelse[0]
            if (len(t.targets) == 1 and t.targets == e.targets and isinstance(t.targets[0], Name)
                    and len(t.values) == 1 and len(e.values) == 1
                    and isinstance(t.values[0], Bool) and isinstance(e.values[0], Bool)
                    and t.values[0].v != e.values[0].v and _is_boolean(last.cond)):
                c = last.cond if t.values[0].v else negate(last.cond)
                out[-1] = Assign(t.targets, [c])
                return True
    # if a then v = x or y else v = y end  ->  v = a and x or y
    if isinstance(last, If) and len(last.then) == 1 and len(last.orelse) == 1:
        ta, ea = _assigned(last.then[0]), _assigned(last.orelse[0])
        if (ta and ea and not ta[2] and not ea[2] and ta[0] == ea[0] and isinstance(ta[1], BinOp)
                and ta[1].op == "or" and ta[1].r == ea[1]):
            out[-1] = Assign([Name(ta[0])], [BinOp("or", BinOp("and", last.cond, ta[1].l), ea[1])])
            return True
    # v = a; if v then v = b end  ->  v = a and b   (and the `not v` / or form)
    if isinstance(last, If) and not last.orelse and prev is not None:
        pa = _assigned(prev)
        if pa:
            name, a, _ = pa
            cond = last.cond
            op = None
            if isinstance(cond, Name) and cond.id == name:
                op = "and"
            elif isinstance(cond, UnOp) and cond.op == "not" and isinstance(cond.x, Name) and cond.x.id == name:
                op = "or"
            b = _single_assign(last.then, name) if op else None
            if b is not None and name not in _deps(b):
                out[-2:] = [_rewrite(prev, name, BinOp(op, a, b))]
                return True
    # local v; v = x  ->  local v = x
    if isinstance(last, Assign) and isinstance(prev, Local) and not prev.values and len(prev.names) == 1:
        pa = _assigned(last)
        if pa and pa[0] == prev.names[0] and pa[0] not in _deps(pa[1]):
            out[-2:] = [Local([pa[0]], [pa[1]])]
            return True
    return False


def _is_boolean(e) -> bool:
    if isinstance(e, UnOp) and e.op == "not":
        return True
    if isinstance(e, BinOp) and e.op in _BOOLISH:
        return True
    if isinstance(e, BinOp) and e.op in ("and", "or"):
        return _is_boolean(e.l) and _is_boolean(e.r)
    return isinstance(e, Bool)
