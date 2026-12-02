"""Basic blocks, dominators, post-dominators and register liveness for one proto."""
from dataclasses import dataclass, field

from reader import Insn, Proto

COND_D = {"JUMPIF", "JUMPIFNOT", "JUMPIFEQ", "JUMPIFLE", "JUMPIFLT", "JUMPIFNOTEQ", "JUMPIFNOTLE",
          "JUMPIFNOTLT", "JUMPXEQKNIL", "JUMPXEQKB", "JUMPXEQKN", "JUMPXEQKS", "FORNPREP", "FORNLOOP", "FORGLOOP"}
UNCOND_D = {"JUMP", "JUMPBACK", "FORGPREP", "FORGPREP_INEXT", "FORGPREP_NEXT"}
_CMP = {"JUMPIFEQ", "JUMPIFLE", "JUMPIFLT", "JUMPIFNOTEQ", "JUMPIFNOTLE", "JUMPIFNOTLT"}
_ARITH = {"ADD", "SUB", "MUL", "DIV", "MOD", "POW", "IDIV", "AND", "OR", "GETTABLE"}
_ARITHK = {"ADDK", "SUBK", "MULK", "DIVK", "MODK", "POWK", "IDIVK", "ANDK", "ORK", "GETTABLEKS", "GETTABLEN",
           "GETUDATAKS", "MOVE", "NOT", "MINUS", "LENGTH"}
_LOADS = {"LOADNIL", "LOADB", "LOADN", "LOADK", "LOADKX", "GETGLOBAL", "GETUPVAL", "GETIMPORT", "NEWTABLE",
          "DUPTABLE", "NEWCLOSURE", "DUPCLOSURE"}


@dataclass
class Block:
    id: int
    start: int
    end: int  # pc of the last instruction
    insns: list
    succs: list = field(default_factory=list)
    preds: list = field(default_factory=list)


@dataclass
class CFG:
    blocks: list
    entry: int
    idom: dict
    ipdom: dict
    live_in: dict
    live_out: dict


def _rng(a: int, n: int) -> set:
    return set(range(a, a + n))


def is_multret_producer(i: Insn) -> bool:
    return (i.name in ("CALL", "CALLFB") and i.c == 0) or (i.name == "GETVARARGS" and i.b == 0)


def regs_read(i: Insn, top: int | None = None) -> set:
    """Registers i reads. `top` is the base register of the preceding multret producer (for B=0 forms)."""
    n, a, b, c = i.name, i.a, i.b, i.c

    def upto(start):
        return set(range(start, (top if top is not None else start - 1) + 1))

    if n in ("CALL", "CALLFB"):
        return upto(a) if b == 0 else _rng(a, b)
    if n == "RETURN":
        return upto(a) if b == 0 else _rng(a, b - 1)
    if n == "SETLIST":
        return {a} | (upto(b) if c == 0 else _rng(b, c - 1))
    if n in _ARITH:
        return {b, c}
    if n in _ARITHK:
        return {b}
    if n in ("SUBRK", "DIVRK"):
        return {c}
    if n == "CONCAT":
        return set(range(b, c + 1))
    if n in ("SETGLOBAL", "SETUPVAL", "JUMPIF", "JUMPIFNOT", "JUMPXEQKNIL", "JUMPXEQKB", "JUMPXEQKN", "JUMPXEQKS"):
        return {a}
    if n in _CMP:
        return {a, i.aux}
    if n == "SETTABLE":
        return {a, b, c}
    if n in ("SETTABLEKS", "SETTABLEN", "SETUDATAKS"):
        return {a, b}
    if n in ("NAMECALL", "NAMECALLUDATA"):
        return {b}
    if n in ("FORNPREP", "FORGPREP", "FORGPREP_INEXT", "FORGPREP_NEXT"):
        return _rng(a, 3)  # FORNLOOP/FORGLOOP only touch the loop's hidden state
    if n == "CAPTURE":
        return {b} if a in (0, 1) else set()
    return set()


def regs_written(i: Insn) -> set:
    n, a, b, c = i.name, i.a, i.b, i.c
    if n in _LOADS or n in _ARITH or n in _ARITHK or n in ("SUBRK", "DIVRK", "CONCAT"):
        return {a}
    if n in ("CALL", "CALLFB"):
        return {a} if c == 0 else _rng(a, c - 1)
    if n == "GETVARARGS":
        return {a} if b == 0 else _rng(a, b - 1)
    if n in ("NAMECALL", "NAMECALLUDATA"):
        return {a, a + 1}
    if n == "FORNPREP" or n == "FORNLOOP":
        return {a + 2}
    if n == "FORGLOOP":
        return _rng(a + 3, i.aux & 0xFF)
    return set()


def branch_targets(i: Insn) -> list:
    """Targets of i other than fallthrough."""
    if i.name in COND_D or i.name in UNCOND_D:
        return [i.pc + 1 + i.d]
    if i.name == "JUMPX":
        return [i.pc + 1 + i.e]
    if i.name == "LOADB" and i.c:
        return [i.pc + 1 + i.c]
    return []


def falls_through(i: Insn) -> bool:
    return not (i.name in UNCOND_D or i.name in ("JUMPX", "RETURN") or (i.name == "LOADB" and i.c))


def _next_pc(i: Insn) -> int:
    return i.pc + (2 if i.aux is not None else 1)


def _dominators(n: int, entry: int, preds: list, order: list) -> dict:
    """Cooper-Harvey-Kennedy. `order` is reverse postorder of reachable nodes."""
    rpo = {b: k for k, b in enumerate(order)}
    idom = {entry: entry}

    def intersect(x, y):
        while x != y:
            while rpo[x] > rpo[y]:
                x = idom[x]
            while rpo[y] > rpo[x]:
                y = idom[y]
        return x

    changed = True
    while changed:
        changed = False
        for b in order[1:]:
            ps = [p for p in preds[b] if p in idom]
            if not ps:
                continue
            new = ps[0]
            for p in ps[1:]:
                new = intersect(p, new)
            if idom.get(b) != new:
                idom[b] = new
                changed = True
    return idom


def _rpo(entry: int, succs) -> list:
    seen, post, stack = {entry}, [], [(entry, iter(succs(entry)))]
    while stack:
        node, it = stack[-1]
        nxt = next((s for s in it if s not in seen), None)
        if nxt is None:
            post.append(node)
            stack.pop()
        else:
            seen.add(nxt)
            stack.append((nxt, iter(succs(nxt))))
    return post[::-1]


def build_cfg(p: Proto) -> CFG:
    code = p.code
    by_pc = {i.pc: k for k, i in enumerate(code)}
    leaders = {0} if code else set()
    for i in code:
        ts = branch_targets(i)
        leaders.update(t for t in ts if t in by_pc)
        if ts or i.name == "RETURN":
            if _next_pc(i) in by_pc:
                leaders.add(_next_pc(i))
    starts = sorted(leaders)
    blocks, block_of = [], {}
    for bid, s in enumerate(starts):
        k0 = by_pc[s]
        k1 = by_pc[starts[bid + 1]] if bid + 1 < len(starts) else len(code)
        blocks.append(Block(bid, s, code[k1 - 1].pc, code[k0:k1]))
        block_of[s] = bid
    for b in blocks:
        last = b.insns[-1]
        if falls_through(last) and _next_pc(last) in block_of:
            b.succs.append(block_of[_next_pc(last)])
        for t in branch_targets(last):
            if t in block_of:
                b.succs.append(block_of[t])
        for s in b.succs:
            blocks[s].preds.append(b.id)

    idom, ipdom = compute_dominance(blocks)

    # liveness
    use, defs = {}, {}
    for b in blocks:
        u, d, top = set(), set(), None
        for i in b.insns:
            u |= regs_read(i, top) - d
            d |= regs_written(i)
            top = i.a if is_multret_producer(i) else top
        use[b.id], defs[b.id] = u, d
    live_in = {b.id: set() for b in blocks}
    live_out = {b.id: set() for b in blocks}
    changed = True
    while changed:
        changed = False
        for b in reversed(blocks):
            out = set().union(*(live_in[s] for s in b.succs)) if b.succs else set()
            inn = use[b.id] | (out - defs[b.id])
            if out != live_out[b.id] or inn != live_in[b.id]:
                live_out[b.id], live_in[b.id] = out, inn
                changed = True
    return CFG(blocks, 0, idom, ipdom, live_in, live_out)


def _idom_dominates(idom: dict, a: int, b: int) -> bool:
    while True:
        if a == b:
            return True
        nb = idom.get(b)
        if nb is None or nb == b:
            return False
        b = nb


def compute_dominance(blocks: list) -> tuple:
    """(idom, ipdom) for blocks whose succs/preds are filled in. Block ids must equal list positions."""
    n = len(blocks)
    if not n:
        return {}, {}
    idom = _dominators(n, 0, [b.preds for b in blocks], _rpo(0, lambda x: blocks[x].succs))
    # post-dominators on the reverse graph with virtual exit -1
    exits = [b.id for b in blocks if not b.succs]
    # a loop with no way out (`while true do ... end` without break) never reaches an exit; its latches act as
    # exits, so the code inside it still gets post-dominators (join points)
    reach, stack = set(exits), list(exits)
    while stack:
        for pr in blocks[stack.pop()].preds:
            if pr not in reach:
                reach.add(pr)
                stack.append(pr)
    for b in blocks:
        if b.id in idom and b.id not in reach and any(_idom_dominates(idom, t, b.id) for t in b.succs):
            exits.append(b.id)
    extra = set(exits) - {b.id for b in blocks if not b.succs}
    rsucc = lambda x: exits if x == -1 else blocks[x].preds  # noqa: E731
    rpreds = {b.id: list(b.succs) + ([-1] if not b.succs or b.id in extra else []) for b in blocks}
    rpreds[-1] = []
    pd = _dominators(n + 1, -1, rpreds, _rpo(-1, rsucc))
    ipdom = {b.id: (None if pd.get(b.id, -1) == -1 else pd[b.id]) for b in blocks}
    return idom, ipdom


def reachable(g: CFG) -> set:
    """Ids of blocks reachable from the entry."""
    seen, stack = set(), [g.entry] if g.blocks else []
    while stack:
        b = stack.pop()
        if b not in seen:
            seen.add(b)
            stack.extend(g.blocks[b].succs)
    return seen


def dominates(g: CFG, a: int, b: int) -> bool:
    while True:
        if a == b:
            return True
        nb = g.idom.get(b)
        if nb is None or nb == b:
            return False
        b = nb
