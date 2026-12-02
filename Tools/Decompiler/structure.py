"""Rebuild structured control flow (if/elseif/else, short-circuit conditions) from lifted basic blocks."""
from dataclasses import dataclass, field

import cfg as cfgmod
import lift
from nodes import (Assign, BinOp, Bool, Break, Comment, Continue, GenFor, Goto, If, Label, Local, Name, Number,
                   NumFor, Repeat, Return,
                   UnOp, While)

_FLIP = {"==": "~=", "~=": "=="}
_BOOLISH = {"==", "~=", "<", "<=", ">", ">="}


@dataclass
class SBlock:
    id: int
    stmts: list
    cond: object  # condition for taking succs[1], or None
    succs: list = field(default_factory=list)
    preds: list = field(default_factory=list)
    loop: tuple | None = None  # ("fornprep", var, start, limit, step), ("forgprep", iters), ...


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
            if x.cond is None or x.loop is not None or len(x.succs) != 2:
                continue
            xf, xt = x.succs
            for y_id, y_is_taken in ((xf, False), (xt, True)):
                y = blocks[y_id]
                if y is x or y.cond is None or y.stmts or y.loop is not None or len(y.preds) != 1 or len(y.succs) != 2:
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


@dataclass
class Loop:
    cont: int | None  # block a `continue` jumps to
    exit: int | None  # block a `break` jumps to
    alt: int | None = None  # block a break jumps to past the normal-exit code (see _alt_exit)
    flag: str | None = None  # local set to true before such a break


class _Structurer:
    def __init__(self, blocks: list, namer=None):
        self.blocks = blocks
        self.namer = namer
        self.idom, self.ipdom = cfgmod.compute_dominance(blocks)
        self.done = set()
        self.visits = {}
        self.fallback = False
        self._after_loop = None
        self.backedges = {}  # header -> latches
        for b in blocks:
            for t in b.succs:
                if self._dom(t, b.id):
                    self.backedges.setdefault(t, []).append(b.id)

    def _dom(self, a: int, b: int) -> bool:
        while True:
            if a == b:
                return True
            nb = self.idom.get(b)
            if nb is None or nb == b:
                return False
            b = nb

    def _loop_body(self, header: int) -> set:
        body, stack = {header}, list(self.backedges.get(header, []))
        while stack:
            x = stack.pop()
            if x not in body:
                body.add(x)
                stack.extend(self.blocks[x].preds)
        return body

    def region(self, entry, stops: frozenset, end=None, loop=None, tail=None, skip_loop_at=None) -> list:
        """Statements for blocks from entry until `end` (natural exit) or another stop.

        Reaching loop.exit emits `break`, reaching loop.cont emits `continue` (unless that is `end`).
        `tail` is a block whose statements are appended when reached, ending the region (loop latches)."""
        out = []
        b = entry
        first = True
        while b is not None:
            at_header = first and b == skip_loop_at
            first = False
            if b == end and not at_header:
                break
            if b == tail:
                self.done.add(b)
                out.extend(self.blocks[b].stmts)
                break
            if loop is not None and b == loop.exit:
                out.append(Break())
                break
            if loop is not None and b == loop.alt:
                out += ([Assign([Name(loop.flag)], [Bool(True)])] if loop.flag else []) + [Break()]
                break
            if loop is not None and b == loop.cont and not at_header:
                out.append(Continue())
                break
            if b in stops and not at_header:
                break
            blk = self.blocks[b]
            if b in self.backedges and b != skip_loop_at and b not in self.done:
                out.extend(self.loop(b, stops))
                b = self._after_loop
                continue
            if b in self.done:
                # a region shared by two paths (value chains like `a or b and c`) is structured again for each path;
                # only one path runs, so this is safe. Loops are never duplicated.
                self.visits[b] = self.visits.get(b, 1) + 1
                tiny_exit = not blk.succs and len(blk.stmts) <= 2  # a shared `return`: copying it costs a line
                if blk.loop is not None or b in self.backedges or (self.visits[b] > 4 and not tiny_exit):
                    raise lift.LiftError(f"block {b} reached twice (unstructured flow)")
            self.done.add(b)
            out.extend(blk.stmts)
            if blk.loop is not None and blk.loop[0] in ("fornprep", "forgprep"):
                res = self.for_loop(blk, stops)
                out.extend(res if isinstance(res, list) else [res])
                b = self._after_loop
                continue
            succs = list(dict.fromkeys(blk.succs))
            if blk.cond is not None and len(succs) == 2:
                f, t = blk.succs
                join = self.ipdom.get(b)
                if join is not None and join != end and not self._dom(b, join):
                    join = end  # the paths meet outside this region: every arm leaves or reaches `end`
                inner = stops | ({end} if end is not None else set())
                then_part = self.region(f, inner, join, loop) if f != join else []
                else_part = self.region(t, inner, join, loop) if t != join else []
                if not then_part and else_part:
                    then_part, else_part, cond = else_part, [], blk.cond
                else:
                    cond = negate(blk.cond)
                if (else_part and then_part and isinstance(then_part[-1], (Return, Break, Continue))
                        and not (len(else_part) == 1 and isinstance(else_part[0], If))):
                    out.append(If(cond, then_part, []))  # guard clause: no else needed after a jump out
                    out.extend(else_part)
                else:
                    out.append(If(cond, then_part, else_part))
                b = join
            elif succs:
                b = succs[0]
            else:
                b = None
        return out

    def for_loop(self, blk, stops: frozenset):
        kind = blk.loop[0]
        if kind == "fornprep":
            _, var, start, limit, step = blk.loop
            body_start, exit_ = blk.succs[0], blk.succs[1]
            latch = next((p for p in self.blocks[body_start].preds
                          if self.blocks[p].loop and self.blocks[p].loop[0] == "fornloop"), None)
            if latch is None:
                raise lift.LiftError(f"FORNPREP in block {blk.id} has no FORNLOOP")
            lp = self._alt_exit(Loop(latch, exit_), body_start)
            body = self.region(body_start, stops | {exit_} | ({lp.alt} if lp.alt is not None else set()), None, lp,
                               tail=latch, skip_loop_at=body_start)
            self._after_loop = exit_
            step = None if isinstance(step, Number) and step.v == 1 else step
            return self._wrap_alt(lp, NumFor(var, start, limit, step, _strip_continue(body)))
        _, iters = blk.loop
        latch = blk.succs[0]
        lb = self.blocks[latch]
        if not lb.loop or lb.loop[0] != "forgloop":
            raise lift.LiftError(f"FORGPREP in block {blk.id} does not jump to FORGLOOP")
        exit_, body_start = lb.succs[0], lb.succs[1]
        self.done.add(latch)
        lp = self._alt_exit(Loop(latch, exit_), latch)
        body = self.region(body_start, stops | {exit_} | ({lp.alt} if lp.alt is not None else set()), latch, lp)
        self._after_loop = exit_
        return self._wrap_alt(lp, GenFor(lb.loop[1], iters, _strip_continue(body)))

    def _alt_exit(self, lp: "Loop", header: int) -> "Loop":
        """Find a break that jumps past the loop's normal-exit code.

        The compiler emits this when an inlined function returns from inside a loop: the normal exit runs some
        statements (e.g. `found = nil`) and then falls into the block the break jumps to."""
        e = self.blocks[lp.exit] if lp.exit is not None else None
        if (self.namer is None or e is None or e.cond is not None or e.loop is not None or len(e.succs) != 1
                or lp.exit in self.done):
            return lp
        target = e.succs[0]
        body = self._loop_body(header)
        if target in body or not self._breaks_to(body, header, lp.exit, target):
            return lp
        # with nothing to skip, jumping to the target is a plain break
        return Loop(lp.cont, lp.exit, target, self.namer.fresh("broke") if e.stmts else None)

    def _breaks_to(self, body: set, header: int, exit_: int, target: int) -> bool:
        """Does a path leave the loop body and reach target without passing the normal exit?"""
        seen, stack = set(), [s for x in body for s in self.blocks[x].succs if s not in body and s != exit_]
        while stack:
            y = stack.pop()
            if y == target:
                return True
            if y in seen or y == exit_ or not self._dom(header, y):
                continue
            seen.add(y)
            stack.extend(self.blocks[y].succs)
        return False

    def _wrap_alt(self, lp: "Loop", stmt) -> list | object:
        if lp.alt is None:
            return stmt
        e = self.blocks[lp.exit]
        self.done.add(lp.exit)
        self._after_loop = lp.alt
        if lp.flag is None:
            return stmt
        return [Local([lp.flag], [Bool(False)]), stmt, If(UnOp("not", Name(lp.flag)), list(e.stmts), [])]

    def loop(self, h: int, stops: frozenset) -> list:
        """while / repeat loop whose header is h."""
        body_set = self._loop_body(h)
        exits = sorted({s for x in body_set for s in self.blocks[x].succs if s not in body_set})
        hb = self.blocks[h]
        latches = self.backedges[h]
        # while: the header tests and leaves the loop
        if hb.cond is not None and not hb.stmts and hb.loop is None:
            f, t = hb.succs
            if (f in body_set) != (t in body_set):
                stay, exit_ = (f, t) if f in body_set else (t, f)
                cond = hb.cond if stay == t else negate(hb.cond)
                self.done.add(h)
                body = self.region(stay, stops | {exit_}, h, Loop(h, exit_))
                self._after_loop = exit_
                return [While(cond, _strip_continue(body))]
        # repeat ... until: a single latch tests and leaves the loop
        if len(latches) == 1:
            p = self.blocks[latches[0]]
            if (p.cond is None and p.loop is None and not p.stmts and len(p.preds) == 1 and p.id != h
                    and self.blocks[p.preds[0]].cond is not None):
                q = self.blocks[p.preds[0]]  # `until c` tests in q, then an unconditional JUMPBACK in p
                if p.id in q.succs and len(set(q.succs)) == 2:
                    exit_ = q.succs[0] if q.succs[1] == p.id else q.succs[1]
                    if exit_ not in body_set:
                        until = q.cond if q.succs[1] == exit_ else negate(q.cond)
                        self.done.add(p.id)
                        body = self.region(h, stops | {exit_}, None, Loop(q.id, exit_), tail=q.id, skip_loop_at=h)
                        self._after_loop = exit_
                        return [Repeat(_strip_continue(body), until)]
            if p.cond is not None and p.loop is None and h in p.succs and len(set(p.succs)) == 2:
                f, t = p.succs
                exit_ = t if f == h else f
                if exit_ not in body_set:
                    until = p.cond if t == exit_ else negate(p.cond)
                    body = self.region(h, stops | {exit_}, None, Loop(p.id, exit_), tail=p.id, skip_loop_at=h)
                    self._after_loop = exit_
                    return [Repeat(_strip_continue(body), until)]
        # while true with breaks
        exit_ = exits[0] if len(exits) == 1 else None
        if len(exits) > 1:
            exit_ = self.ipdom.get(h)
            if exit_ in body_set:
                exit_ = None
        body = self.region(h, stops | ({exit_} if exit_ is not None else set()), h, Loop(h, exit_),
                           skip_loop_at=h)
        self._after_loop = exit_
        return [While(Bool(True), _strip_continue(body))]


def _strip_continue(body: list) -> list:
    """A `continue` as the last statement of a loop body does nothing."""
    while body and isinstance(body[-1], Continue):
        body = body[:-1]
    if body and isinstance(body[-1], If):
        last = body[-1]
        last.then, last.orelse = _strip_continue(last.then), _strip_continue(last.orelse)
    return body


def structure_function(ctx, lifted: dict) -> tuple:
    """Return (body statements, used_fallback)."""
    g = ctx.cfg
    blocks = []
    for blk in g.blocks:
        stmts, term = lifted[blk.id]
        is_loop = isinstance(term, tuple)
        cond = term if len(blk.succs) == 2 and not is_loop else None
        sb = SBlock(blk.id, list(stmts), cond, list(blk.succs), list(blk.preds))
        sb.loop = term if is_loop else None
        blocks.append(sb)
    _merge_conditions(blocks)
    try:
        s = _Structurer(blocks, ctx.namer)
        body = s.region(g.entry, frozenset())
        return simplify(body), s.fallback
    except lift.LiftError:
        return _goto_fallback(g, blocks), True


def _goto_fallback(g, blocks: list) -> list:
    """Unstructured flow: every block in pc order behind a label, jumps written as `-- goto` comments."""
    label = {b.id: f"L{b.start}" for b in g.blocks}
    live = cfgmod.reachable(g)
    reachable = [b for b in blocks if b.id in live]
    out = []
    for k, b in enumerate(reachable):
        nxt = reachable[k + 1].id if k + 1 < len(reachable) else None
        out.append(Label(label[b.id]))
        out.extend(b.stmts)
        if b.loop is not None:
            out.append(Comment(f"loop control: {b.loop[0]}"))
        if b.cond is not None and len(b.succs) == 2:
            out.append(If(b.cond, [Goto(label[b.succs[1]])], []))
            if b.succs[0] != nxt:
                out.append(Goto(label[b.succs[0]]))
        elif b.succs and b.succs[-1] != nxt:
            out.append(Goto(label[b.succs[-1]]))
    return out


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
