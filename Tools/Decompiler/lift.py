"""Register IR -> statements and expressions, one basic block at a time.

Register values are grouped into "webs" (definitions joined by shared uses). A web with one definition and one use
in the same block is a temporary and gets inlined into its use. Any other web is a variable with one name.
"""
from dataclasses import dataclass, field

import cfg as cfgmod
from nodes import (Assign, BinOp, Bool, Call, CallStmt, Function, Global, Index, Local, LocalFunction, Name, Nil,
                   Number, Paren, Return, String, Table, UnOp, Vararg)
from reader import Insn, Module, Proto

_BIN = {"ADD": "+", "SUB": "-", "MUL": "*", "DIV": "/", "MOD": "%", "POW": "^", "IDIV": "//", "AND": "and",
        "OR": "or"}
_BINK = {k + "K": v for k, v in _BIN.items()}
_UN = {"NOT": "not", "MINUS": "-", "LENGTH": "#"}
_CMP = {"JUMPIFEQ": "==", "JUMPIFLE": "<=", "JUMPIFLT": "<", "JUMPIFNOTEQ": "~=", "JUMPIFNOTLE": "<=",
        "JUMPIFNOTLT": "<"}
_SKIP = {"NOP", "BREAK", "COVERAGE", "PREPVARARGS", "CLOSEUPVALS", "FASTCALL", "FASTCALL1", "FASTCALL2",
         "FASTCALL2K", "FASTCALL3", "FASTPCALL", "JUMP", "JUMPBACK", "JUMPX"}


class LiftError(Exception):
    pass


class Namer:
    """Hands out names that are unique across a whole module, so nested functions never shadow each other."""

    def __init__(self):
        self.used = set()
        self.n = 0

    def _take(self, base: str) -> str:
        name, k = base, 1
        while name in self.used:
            k += 1
            name = f"{base}_{k}"
        self.used.add(name)
        return name

    def fresh(self, prefix: str = "v") -> str:
        while True:
            self.n += 1
            name = f"{prefix}{self.n}"
            if name not in self.used:
                self.used.add(name)
                return name

    def named(self, base: str) -> str:
        return self._take(base)


@dataclass
class Web:
    id: int
    defs: list = field(default_factory=list)  # (pc, reg); pc -1 = parameter
    uses: list = field(default_factory=list)  # (pc, reg), without table-constructor stores
    all_uses: list = field(default_factory=list)
    captured: bool = False
    byref: bool = False  # captured by reference by a closure
    multi: bool = False
    loopvar: bool = False  # declared by a for statement
    temp: bool = False
    name: str | None = None
    decl_pc: int | None = None  # declare with `local` at this def
    decl_block: int | None = None  # or predeclare `local name` at the start of this block


@dataclass
class Pend:
    expr: object
    kind: str  # "pure", "mem" or "effect"
    deps: set
    seq: int
    flushed: bool = False  # already turned into a local by flush()


def walk(e):
    stack = [e]
    while stack:
        x = stack.pop()
        yield x
        if isinstance(x, Index):
            stack += [x.obj, x.key]
        elif isinstance(x, Call):
            stack += [x.fn, *x.args]
        elif isinstance(x, BinOp):
            stack += [x.l, x.r]
        elif isinstance(x, UnOp):
            stack.append(x.x)
        elif isinstance(x, Table):
            stack += x.array
            for k, v in x.hash:
                stack += [k, v]


def classify(e, mutable: set) -> tuple:
    """("pure" | "mem" | "effect", names read). `mutable` holds names a call can change: upvalues and locals
    captured by reference. "mem" values must not move past a call or store; "effect" values must keep call order."""
    kind, deps = "pure", set()
    for x in walk(e):
        if isinstance(x, Call):
            kind = "effect"
        elif isinstance(x, (Index, Global)) or (isinstance(x, UnOp) and x.op == "#"):
            kind = "mem" if kind == "pure" else kind
        elif isinstance(x, Name):
            deps.add(x.id)
            if x.id in mutable and kind == "pure":
                kind = "mem"
        elif isinstance(x, Function):
            deps.update(x.upvals)  # a closure refers to the variables it captures
    return kind, deps


def side_effecting(e) -> bool:
    """Evaluating e can run code: a call, or an index that may hit __index."""
    return any(isinstance(x, (Call, Index)) for x in walk(e))


def const_expr(m: Module, p: Proto, idx: int):
    c = p.k[idx]
    if c.kind == "nil":
        return Nil()
    if c.kind == "bool":
        return Bool(c.value)
    if c.kind == "number":
        return Number(c.value)
    if c.kind == "string":
        return String(c.value)
    if c.kind == "import":
        e = Global(c.value[0].decode("utf-8", errors="replace"))
        for part in c.value[1:]:
            e = Index(e, String(part))
        return e
    if c.kind == "vector":
        return Call(Index(Global("vector"), String(b"create")), [Number(v) for v in c.value[:3]])
    if c.kind == "table":
        return Table()
    if c.kind == "table_k":
        return Table([], [(const_expr(m, p, ki), const_expr(m, p, vi)) for ki, vi in c.value if vi >= 0])
    raise LiftError(f"constant {idx} of kind {c.kind} used as a value")


@dataclass
class FnCtx:
    module: Module
    proto: Proto
    cfg: object
    namer: Namer
    upnames: list
    decompile_child: object = None  # callable(proto_id, upnames) -> Function
    webs: list = field(default_factory=list)
    def_web: dict = field(default_factory=dict)
    use_web: dict = field(default_factory=dict)
    params: list = field(default_factory=list)

    def __post_init__(self):
        analyze(self)


def _multi_def(i: Insn) -> bool:
    return i.name in ("CALL", "CALLFB", "GETVARARGS") and len(cfgmod.regs_written(i)) > 1


_FORGPREPS = ("FORGPREP", "FORGPREP_INEXT", "FORGPREP_NEXT")


def _defs_while_captured(g, cap: Insn, r: int, rin: dict) -> list:
    """Definitions of register r on any path from a CAPTURE REF until the upvalue is closed, plus every
    definition reaching a block on such a path (an open upvalue's register is never reused for another local)."""
    pos = {}
    for b in g.blocks:
        for k, i in enumerate(b.insns):
            pos[i.pc] = (b.id, k)
    found, seen = [], set()
    stack = [pos[cap.pc]]
    while stack:
        bid, k = stack.pop()
        insns = g.blocks[bid].insns
        stop = False
        for i in insns[k + 1:] if (bid, k) == pos[cap.pc] else insns[k:]:
            if i.name == "CLOSEUPVALS" and i.a <= r:
                stop = True
                break
            if r in cfgmod.regs_written(i):
                found.append((i.pc, r))
        if stop:
            continue
        for s in g.blocks[bid].succs:
            if s not in seen:
                seen.add(s)
                stack.append((s, 0))
                found.extend(d for d in rin.get(s, {}).get(r, ()) if d[0] >= 0)
    return found


def _operand_regs(i: Insn) -> list:
    """Register operands with repetition, for instructions that can name one register twice."""
    if i.name in _BIN or i.name == "GETTABLE":
        return [i.b, i.c]
    if i.name == "SETTABLE":
        return [i.a, i.b, i.c]
    if i.name in _CMP:
        return [i.a, i.aux]
    return []


def analyze(ctx: FnCtx):
    """Build webs from reaching definitions, classify them and choose names and declaration points."""
    p, g = ctx.proto, ctx.cfg
    parent = {}

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a, b):
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    defs_in_block = {}
    for b in g.blocks:
        out = {}
        for i in b.insns:
            for r in cfgmod.regs_written(i):
                d = (i.pc, r)
                parent[d] = d
                out[r] = {d}
        defs_in_block[b.id] = out
    params = [(-1, r) for r in range(p.numparams)]
    for d in params:
        parent[d] = d

    # reaching definitions per register
    rin = {b.id: {} for b in g.blocks}
    rout = {b.id: {} for b in g.blocks}
    if g.blocks:
        rin[g.entry] = {r: {(-1, r)} for r in range(p.numparams)}
    changed = True
    while changed:
        changed = False
        for b in g.blocks:
            inn = {} if b.id != g.entry else {r: {(-1, r)} for r in range(p.numparams)}
            for pr in b.preds:
                for r, ds in rout[pr].items():
                    inn.setdefault(r, set()).update(ds)
            out = {r: set(ds) for r, ds in inn.items()}
            out.update({r: set(ds) for r, ds in defs_in_block[b.id].items()})
            if inn != rin[b.id] or out != rout[b.id]:
                rin[b.id], rout[b.id] = inn, out
                changed = True

    uses = {}  # use (pc, reg) -> set of defs
    ctor = set()  # uses that store into a table (do not count against inlining a table constructor)
    captured, multi, byref = set(), set(), set()
    for b in g.blocks:
        cur = {r: set(ds) for r, ds in rin[b.id].items()}
        top = None
        for i in b.insns:
            for r in cfgmod.regs_read(i, top):
                ds = cur.get(r)
                if not ds:
                    continue
                uses[(i.pc, r)] = ds
                if ((i.name in ("SETTABLE", "SETTABLEKS", "SETTABLEN", "SETUDATAKS") and r == i.b
                     and r != i.a and not (i.name == "SETTABLE" and r == i.c))
                        or (i.name == "SETLIST" and r == i.a)):
                    ctor.add((i.pc, r))
                first = next(iter(ds))
                for d in ds:
                    union(first, d)
                if i.name == "CAPTURE":
                    captured.add(first)
                    if i.a == 1:  # captured by reference: later writes are visible to the closure
                        for d in _defs_while_captured(g, i, r, rin):
                            parent.setdefault(d, d)
                            union(first, d)
                        byref.add(first)
            top = i.a if cfgmod.is_multret_producer(i) else top
            for r in cfgmod.regs_written(i):
                cur[r] = {(i.pc, r)}
                if _multi_def(i):
                    multi.add((i.pc, r))

    webs = {}
    for d in parent:
        root = find(d)
        w = webs.setdefault(root, Web(len(webs)))
        w.defs.append(d)
        ctx.def_web[d] = w
    block_of = {}
    for b in g.blocks:
        for i in b.insns:
            block_of[i.pc] = b.id
    for u, ds in uses.items():
        w = webs[find(next(iter(ds)))]
        ctx.use_web[u] = w
        w.all_uses.append(u)
        if u not in ctor:
            w.uses.append(u)
    for w in webs.values():
        # a table stored into from another block cannot stay a pending constructor
        if len(w.defs) == 1 and w.defs[0][0] >= 0:
            dblock = block_of[w.defs[0][0]]
            if any(block_of[pc] != dblock for pc, _ in w.all_uses):
                w.uses = list(w.all_uses)
    for d in captured:
        webs[find(d)].captured = True
    for d in byref:
        webs[find(d)].byref = True
    for i in p.code:
        ops = _operand_regs(i)
        for r in {r for r in ops if ops.count(r) > 1}:
            ds = uses.get((i.pc, r))
            if ds:
                webs[find(next(iter(ds)))].captured = True  # read twice by one instruction: needs a name
    by_pc = {i.pc: i for i in p.code}
    for d in multi:
        webs[find(d)].multi = True
    # `for k, v in pairs(t)`: the iterator call's results feed only the FORGPREP, so they stay inline
    for i in p.code:
        if _multi_def(i) and i.name != "GETVARARGS":
            ws = [webs[find((i.pc, r))] for r in cfgmod.regs_written(i)]
            if all(len(w.defs) == 1 and len(w.all_uses) == 1 and by_pc[w.all_uses[0][0]].name in _FORGPREPS
                   for w in ws) and len({w.all_uses[0][0] for w in ws}) == 1:
                for w in ws:
                    w.multi = False
    for d in list(parent):
        if d[0] >= 0 and by_pc[d[0]].name in ("FORNPREP", "FORNLOOP", "FORGLOOP"):
            webs[find(d)].loopvar = True

    def point_dominates(a_pc, b_pc):
        if a_pc == -1:
            return True
        ba, bb = block_of[a_pc], block_of[b_pc]
        if ba == bb:
            return a_pc < b_pc
        return cfgmod.dominates(g, ba, bb)

    loops = _natural_loops(g)
    ctx.params = [ctx.namer.fresh("a") for _ in range(p.numparams)]
    for w in webs.values():
        w.defs.sort()
        w.uses.sort()
        is_param = any(pc == -1 for pc, _ in w.defs)
        dpc = w.defs[0][0]
        w.temp = (not is_param and not w.captured and not w.multi and len(w.defs) == 1 and len(w.uses) == 1
                  and block_of[w.uses[0][0]] == block_of[dpc] and w.uses[0][0] > dpc
                  and all(pc <= w.uses[0][0] for pc, _ in w.all_uses))
        dead = (not w.uses and not w.multi and not is_param and len(w.defs) == 1
                and all(block_of[pc] == block_of[dpc] for pc, _ in w.all_uses))
        if w.temp or dead:
            w.temp = True  # dead values are handled like temporaries
            continue
        if is_param:
            w.name = ctx.params[next(r for pc, r in w.defs if pc == -1)]
            continue
        w.name = _pick_name(ctx, w)
        if w.loopvar:
            continue
        first = w.defs[0][0]
        others = [pc for pc, _ in w.defs[1:]] + [pc for pc, _ in w.all_uses]
        if all(point_dominates(first, q) and q != first for q in others):
            w.decl_pc = first
        else:
            blocks = {block_of[pc] for pc, _ in w.defs} | {block_of[pc] for pc, _ in w.all_uses}
            w.decl_block = _outside_loops(g, _common_dominator(g, blocks), blocks, loops)
    ctx.webs = list(webs.values())


def _pick_name(ctx: FnCtx, w: Web) -> str:
    p = ctx.proto
    pc, reg = w.defs[0]
    for lv in p.locvars:
        if lv.reg == reg and lv.start <= pc + 2 and pc < lv.end and lv.name:
            return ctx.namer.named(lv.name)
    i = next((i for i in p.code if i.pc == pc), None)
    if i is not None and i.name in ("NEWCLOSURE", "DUPCLOSURE") and len(w.defs) == 1:
        child = _child_id(p, i)
        dn = ctx.module.protos[child].debugname if child is not None and child < len(ctx.module.protos) else None
        if dn and dn.isidentifier():
            return ctx.namer.named(dn)
    return ctx.namer.fresh("v")


def _natural_loops(g) -> list:
    """(header, body block ids) for every back edge target."""
    out = []
    for h in {t for b in g.blocks for t in b.succs if cfgmod.dominates(g, t, b.id)}:
        body, stack = {h}, [b.id for b in g.blocks if h in b.succs and cfgmod.dominates(g, h, b.id)]
        while stack:
            x = stack.pop()
            if x not in body:
                body.add(x)
                stack.extend(g.blocks[x].preds)
        out.append((h, body))
    return out


def _outside_loops(g, decl: int, blocks: set, loops: list) -> int:
    """Move a declaration block out of every loop that does not hold all of the variable's blocks."""
    changed = True
    while changed:
        changed = False
        for h, body in loops:
            if decl in body and not blocks <= body and g.idom.get(h, h) != h:
                decl, changed = g.idom[h], True
    return decl


def _common_dominator(g, blocks: set) -> int:
    def chain(b):
        out = [b]
        while g.idom.get(b, b) != b:
            b = g.idom[b]
            out.append(b)
        return out

    it = iter(blocks)
    common = chain(next(it))
    for b in it:
        cb = set(chain(b))
        common = [x for x in common if x in cb]
    return common[0] if common else g.entry


def _child_id(p: Proto, i: Insn) -> int | None:
    if i.name == "NEWCLOSURE":
        return p.children[i.d] if 0 <= i.d < len(p.children) else None
    c = p.k[i.d] if 0 <= i.d < len(p.k) else None
    return c.value if c is not None and c.kind == "closure" else None


class _BlockLifter:
    def __init__(self, ctx: FnCtx, block):
        self.ctx, self.block = ctx, block
        self.out = []
        self.pend: dict = {}
        self.seq = 0
        self.upset = set(ctx.upnames) | {w.name for w in ctx.webs if w.byref and w.name}
        self.open = {}  # reg (temporary) or name (variable) -> Table constructor still open for folding
        self.multret = None  # expression producing multiple values, consumed by the next B=0 form

    # ---- statements and pending values
    def emit(self, stmt, kind: str = "effect", writes: set = frozenset()):
        victims = set()
        for r, pd in self.pend.items():
            if self.multret and self.multret[0] == r:
                continue  # consumed by the very next instruction
            if (pd.deps & writes or (kind == "effect" and pd.kind != "pure")
                    or (kind == "mem" and pd.kind == "effect")):
                victims.add(r)
        if victims:
            self.flush(victims)
        self.out.append(stmt)
        self.open.clear()

    def flush(self, victims: set):
        """Turn pending values into locals: the victims, plus every older impure value (to keep call order)."""
        newest = max(self.pend[r].seq for r in victims)
        for r, pd in sorted(self.pend.items(), key=lambda kv: kv[1].seq):
            if r in victims or (pd.seq < newest and pd.kind != "pure"):
                if pd.flushed or pd.expr is None:
                    continue
                name = self.ctx.namer.fresh("v")
                self.out.append(Local([name], [pd.expr]))
                self.pend[r] = Pend(Name(name), "pure", {name}, pd.seq, flushed=True)
        self.open.clear()

    def read(self, i: Insn, r: int):
        w = self.ctx.use_web.get((i.pc, r))
        if w is None:
            raise LiftError(f"R{r} read at pc {i.pc} has no definition")
        if not w.temp:
            return Name(w.name)
        pd = self.pend.pop(r, None)
        if pd is None:
            raise LiftError(f"temporary R{r} at pc {i.pc} has no pending value")
        return pd.expr

    def write(self, i: Insn, r: int, e):
        w = self.ctx.def_web.get((i.pc, r))
        if w is None:
            raise LiftError(f"no web for write R{r} at pc {i.pc}")
        kind, deps = classify(e, self.upset)
        if w.temp:
            if r in self.pend:  # overwritten before use: dead value
                self.drop(r)
            if not w.uses and not w.all_uses:
                if side_effecting(e):
                    self.emit(CallStmt(e) if isinstance(e, Call) else Local(["_"], [e]))
                return
            self.seq += 1
            self.pend[r] = Pend(e, kind, deps, self.seq)
            if isinstance(e, Table):
                self.open[r] = e
            return
        stmt = self.bind(w, i.pc, e)
        self.emit(stmt, "effect" if kind == "effect" else "mem" if kind == "mem" else "pure", {w.name})
        if isinstance(e, Table):
            self.open[w.name] = e

    def bind(self, w: Web, pc: int, e):
        if w.decl_pc == pc:
            if isinstance(e, Function):
                return LocalFunction(w.name, e)
            return Local([w.name], [] if isinstance(e, Nil) else [e])
        return Assign([Name(w.name)], [e])

    def drop(self, r: int):
        pd = self.pend.pop(r)
        if pd.expr is not None and side_effecting(pd.expr):
            self.emit(CallStmt(pd.expr) if isinstance(pd.expr, Call) else Local(["_"], [pd.expr]))

    def take_range(self, i: Insn, start: int, count: int) -> list:
        """Read count registers from start; count < 0 means up to the pending multret value."""
        if count >= 0:
            vals = [self.read(i, r) for r in range(start, start + count)]
            if vals and isinstance(vals[-1], (Call, Vararg)):
                vals[-1] = Paren(vals[-1])  # a single value, not the whole list
            return vals
        if self.multret is None:
            raise LiftError(f"B=0 form at pc {i.pc} without a multret producer")
        top, _ = self.multret
        vals = [self.read(i, r) for r in range(start, top + 1)]
        self.multret = None
        return vals

    def keep_order(self, i: Insn, call: Insn | None):
        """Before i uses pending impure values, materialize older impure values it does not use, so reads and
        calls still run in their original order."""
        top = self.multret[0] if self.multret else None
        regs = cfgmod.regs_read(i, top) | (cfgmod.regs_read(call, top) if call is not None else set())
        used = [pd.seq for r, pd in self.pend.items() if r in regs and pd.kind != "pure"]
        if not used:
            return
        newest = max(used)
        older = {r for r, pd in self.pend.items()
                 if r not in regs and pd.kind != "pure" and pd.seq < newest and pd.expr is not None
                 and not (self.multret and self.multret[0] == r)}
        if older:
            self.flush(older)

    def table_ref(self, i: Insn, treg: int):
        """The table operand of a store. A temporary table keeps its pending value; it is not consumed."""
        w = self.ctx.use_web.get((i.pc, treg))
        if w is None:
            raise LiftError(f"R{treg} read at pc {i.pc} has no definition")
        if not w.temp:
            return Name(w.name)
        if treg not in self.pend:
            raise LiftError(f"temporary table R{treg} at pc {i.pc} has no pending value")
        if not self.pend[treg].flushed:
            self.flush({treg})
        return self.pend[treg].expr

    def open_table(self, i: Insn, treg: int):
        """(ident, Table) if treg holds a table constructor that can still take fields, else None."""
        w = self.ctx.use_web.get((i.pc, treg))
        if w is None:
            return None
        ident = treg if w.temp else w.name
        table = self.open.get(ident)
        if table is None or (w.temp and (treg not in self.pend or self.pend[treg].expr is not table)):
            return None
        return ident, table

    def fold_table(self, i: Insn, treg: int, key, val) -> bool:
        """Try to add `key = val` into the table constructor still open in treg."""
        held = self.open_table(i, treg)
        if held is None:
            return False
        ident, table = held
        kind_k, deps_k = classify(key, self.upset)
        kind_v, deps_v = classify(val, self.upset)
        if kind_k != "pure" or (isinstance(ident, str) and ident in (deps_k | deps_v)):
            return False
        # a pending read of this table (or anything impure) would see the store too early
        if any(r != treg and (pd.kind != "pure" or (isinstance(ident, str) and ident in pd.deps))
               for r, pd in self.pend.items()):
            return False
        if any(k == key for k, _ in table.hash):
            return False  # a second store to the same key is a separate statement
        to_array = isinstance(key, Number) and key.v == len(table.array) + 1
        if kind_v != "pure" and to_array and any(classify(v, self.upset)[0] != "pure" for _, v in table.hash):
            return False  # array items print before hash items: keep side effects in order
        if to_array:
            table.array.append(Paren(val) if isinstance(val, (Call, Vararg)) else val)
        else:
            table.hash.append((key, val))
        if isinstance(ident, int):
            pd = self.pend[treg]
            self.pend[treg] = Pend(table, *classify(table, self.upset), pd.seq)
        return True

    # ---- instructions
    def run(self):
        ctx, p = self.ctx, self.ctx.proto
        code = self.block.insns
        k = 0
        term = None
        while k < len(code):
            i = code[k]
            n = i.name
            k += 1
            if n in _SKIP or n.startswith("<?op"):
                if n.startswith("<?op"):
                    raise LiftError(f"unknown opcode {i.op} at pc {i.pc}")
                continue
            self.keep_order(i, code[k] if n in ("NAMECALL", "NAMECALLUDATA") and k < len(code) else None)
            if n == "LOADNIL":
                self.write(i, i.a, Nil())
            elif n == "LOADB":
                self.write(i, i.a, Bool(i.b != 0))
            elif n == "LOADN":
                self.write(i, i.a, Number(float(i.d)))
            elif n in ("LOADK", "LOADKX"):
                self.write(i, i.a, const_expr(ctx.module, p, i.d if n == "LOADK" else i.aux))
            elif n == "MOVE":
                self.write(i, i.a, self.read(i, i.b))
            elif n == "GETGLOBAL":
                self.write(i, i.a, Global(p.k[i.aux].value.decode("utf-8", errors="replace")))
            elif n == "SETGLOBAL":
                v = self.read(i, i.a)
                self.emit(Assign([Global(p.k[i.aux].value.decode("utf-8", errors="replace"))], [v]))
            elif n == "GETUPVAL":
                self.write(i, i.a, Name(self.upname(i.b)))
            elif n == "SETUPVAL":
                v = self.read(i, i.a)
                name = self.upname(i.b)
                self.emit(Assign([Name(name)], [v]), "effect", {name})
            elif n == "GETIMPORT":
                self.write(i, i.a, const_expr(ctx.module, p, i.d))
            elif n in ("GETTABLE", "GETTABLEKS", "GETTABLEN", "GETUDATAKS"):
                obj = self.read(i, i.b)
                key = (self.read(i, i.c) if n == "GETTABLE" else Number(float(i.c + 1)) if n == "GETTABLEN"
                       else String(p.k[i.aux].value))
                self.write(i, i.a, Index(obj, key))
            elif n in ("SETTABLE", "SETTABLEKS", "SETTABLEN", "SETUDATAKS"):
                if n == "SETTABLE":
                    key = self.read(i, i.c)
                else:
                    key = Number(float(i.c + 1)) if n == "SETTABLEN" else String(p.k[i.aux].value)
                val = self.read(i, i.a)
                if self.fold_table(i, i.b, key, val):
                    continue
                obj = self.table_ref(i, i.b)
                self.emit(Assign([Index(obj, key)], [val]))
            elif n in _BIN:
                self.write(i, i.a, BinOp(_BIN[n], self.read(i, i.b), self.read(i, i.c)))
            elif n in _BINK:
                self.write(i, i.a, BinOp(_BINK[n], self.read(i, i.b), const_expr(ctx.module, p, i.c)))
            elif n in ("SUBRK", "DIVRK"):
                op = "-" if n == "SUBRK" else "/"
                self.write(i, i.a, BinOp(op, const_expr(ctx.module, p, i.b), self.read(i, i.c)))
            elif n in _UN:
                self.write(i, i.a, UnOp(_UN[n], self.read(i, i.b)))
            elif n == "CONCAT":
                parts = [self.read(i, r) for r in range(i.b, i.c + 1)]
                e = parts[-1]
                for x in reversed(parts[:-1]):
                    e = BinOp("..", x, e)
                self.write(i, i.a, e)
            elif n == "NEWTABLE":
                self.write(i, i.a, Table())
            elif n == "DUPTABLE":
                self.write(i, i.a, const_expr(ctx.module, p, i.d))
            elif n == "SETLIST":
                vals = self.take_range(i, i.b, i.c - 1)
                held = self.open_table(i, i.a)
                impure_hash = held and any(classify(v, self.upset)[0] != "pure" for _, v in held[1].hash)
                impure_vals = any(classify(v, self.upset)[0] != "pure" for v in vals)
                if held and len(held[1].array) + 1 == i.aux and not (impure_hash and impure_vals):
                    ident, table = held
                    table.array.extend(vals)
                    if isinstance(ident, int):
                        pd = self.pend[i.a]
                        self.pend[i.a] = Pend(table, *classify(table, self.upset), pd.seq)
                    continue
                t = self.table_ref(i, i.a)
                for off, v in enumerate(vals):
                    self.emit(Assign([Index(t, Number(float(i.aux + off)))], [v]))
            elif n in ("NAMECALL", "NAMECALLUDATA"):
                obj = self.read(i, i.b)
                method = p.k[i.aux].value.decode("utf-8", errors="replace")
                call = code[k] if k < len(code) else None
                if call is None or call.name not in ("CALL", "CALLFB"):
                    raise LiftError(f"NAMECALL at pc {i.pc} not followed by CALL")
                k += 1
                args = self.take_range(call, call.a + 2, call.b - 2 if call.b else -1)
                if method.isidentifier() and method not in ("and", "or", "not", "end"):
                    e = Call(obj, args, method=method)
                else:
                    e = Call(Index(obj, String(p.k[i.aux].value)), [obj] + args)
                self.finish_call(call, e)
            elif n in ("CALL", "CALLFB"):
                fn = self.read(i, i.a)
                args = self.take_range(i, i.a + 1, i.b - 1 if i.b else -1)
                self.finish_call(i, Call(fn, args))
            elif n == "GETVARARGS":
                if i.b == 0:
                    self.multret = (i.a, Vararg())
                    self.seq += 1
                    self.pend[i.a] = Pend(Vararg(), "pure", set(), self.seq)
                elif i.b == 2:
                    self.write(i, i.a, Vararg())
                else:
                    self.write_multi(i, i.a, i.b - 1, Vararg())
            elif n in ("NEWCLOSURE", "DUPCLOSURE"):
                caps = []
                while k < len(code) and code[k].name == "CAPTURE":
                    caps.append(code[k])
                    k += 1
                ups = []
                for c in caps:
                    if c.a == 2:
                        ups.append(self.upname(c.b))
                    else:
                        w = ctx.use_web.get((c.pc, c.b))
                        if w is None or w.temp or w.name is None:
                            raise LiftError(f"capture of unnamed R{c.b} at pc {c.pc}")
                        ups.append(w.name)
                child = _child_id(p, i)
                if child is None or ctx.decompile_child is None:
                    raise LiftError(f"closure at pc {i.pc} has no child proto")
                w = ctx.def_web.get((i.pc, i.a))
                if w is not None and w.temp and not w.uses and not w.all_uses:
                    continue  # an unused closure (left over after inlining) creates nothing visible
                fn = ctx.decompile_child(child, ups)
                fn.upvals = list(ups)
                self.write(i, i.a, fn)
            elif n == "RETURN":
                vals = self.take_range(i, i.a, i.b - 1 if i.b else -1)
                self.emit(Return(vals))
            elif n in ("JUMPIF", "JUMPIFNOT"):
                v = self.read(i, i.a)
                term = v if n == "JUMPIF" else UnOp("not", v)
            elif n in _CMP:
                a, b = self.read(i, i.a), self.read(i, i.aux)
                c = BinOp(_CMP[n], a, b)
                if c.op in ("<", "<=") and isinstance(a, (Number, String)) and not isinstance(b, (Number, String)):
                    c = BinOp(">" if c.op == "<" else ">=", b, a)  # the compiler turns `x > 2` into `2 < x`
                term = UnOp("not", c) if n in ("JUMPIFNOTLE", "JUMPIFNOTLT") else c
            elif n.startswith("JUMPXEQK"):
                v = self.read(i, i.a)
                if n == "JUMPXEQKNIL":
                    kv = Nil()
                elif n == "JUMPXEQKB":
                    kv = Bool(bool(i.aux & 1))
                else:
                    kv = const_expr(ctx.module, p, i.aux & 0xFFFFFF)
                term = BinOp("~=" if i.aux >> 31 else "==", v, kv)
            elif n == "FORNPREP":
                start, limit, step = self.read(i, i.a + 2), self.read(i, i.a), self.read(i, i.a + 1)
                w = ctx.def_web.get((i.pc, i.a + 2))
                var = w.name if w is not None and w.name else "_"
                term = ("fornprep", var, start, limit, step)
            elif n == "FORNLOOP":
                term = ("fornloop",)
            elif n in _FORGPREPS:
                iters = [self.read(i, r) for r in range(i.a, i.a + 3)]
                iters = [e for e in iters if e is not None]
                while len(iters) > 1 and isinstance(iters[-1], Nil):
                    iters.pop()
                term = ("forgprep", iters)
            elif n == "FORGLOOP":
                names = []
                for r in range(i.a + 3, i.a + 3 + (i.aux & 0xFF)):
                    w = ctx.def_web.get((i.pc, r))
                    names.append(w.name if w is not None and w.name else "_")
                term = ("forgloop", names)
            else:
                raise LiftError(f"unsupported opcode {n} at pc {i.pc}")
        # values that stay pending at block end are dead; keep their side effects
        for r in sorted(self.pend, key=lambda r: self.pend[r].seq):
            if r in self.pend:
                self.drop(r)
        return self.out, term

    def upname(self, idx: int) -> str:
        if idx < len(self.ctx.upnames):
            return self.ctx.upnames[idx]
        return f"upvalue{idx}"

    def finish_call(self, i: Insn, e: Call):
        if i.c == 0:
            self.multret = (i.a, e)
            self.seq += 1
            # a multret call is consumed by the very next B=0 form; earlier impure values go first
            self.pend[i.a] = Pend(e, "effect", classify(e, self.upset)[1], self.seq)
        elif i.c == 1:
            self.emit(CallStmt(e))
        elif i.c == 2:
            self.write(i, i.a, e)
        else:
            self.write_multi(i, i.a, i.c - 1, e)

    def write_multi(self, i: Insn, start: int, count: int, e):
        ws = [self.ctx.def_web[(i.pc, r)] for r in range(start, start + count)]
        if all(w.temp for w in ws):
            kind, deps = classify(e, self.upset)
            self.seq += 1
            self.pend[start] = Pend(e, kind, deps, self.seq)
            for r in range(start + 1, start + count):
                self.pend[r] = Pend(None, "pure", set(), self.seq)
            return
        names = [w.name or self.ctx.namer.fresh("v") for w in ws]
        for w, nm in zip(ws, names):
            w.name = nm
        kind, _ = classify(e, self.upset)
        if all(w.decl_pc == i.pc for w in ws):
            stmt = Local(names, [e])
        else:
            pre = [w.name for w in ws if w.decl_pc == i.pc]
            if pre:
                self.emit(Local(pre, []), "pure")
            stmt = Assign([Name(nm) for nm in names], [e])
        self.emit(stmt, kind if kind != "pure" else "pure", set(names))


def lift_block(ctx: FnCtx, block) -> tuple:
    """Return (statements, terminator). The terminator is the taken-branch condition, ("loop", insn) or None."""
    lifter = _BlockLifter(ctx, block)
    stmts, term = lifter.run()
    pre = [w.name for w in ctx.webs if w.decl_block == block.id and w.name]
    if pre:
        stmts.insert(0, Local(sorted(pre, key=_natural), []))
    return stmts, term


def _natural(name: str):
    digits = "".join(ch for ch in name if ch.isdigit())
    return (name.rstrip("0123456789"), int(digits) if digits else 0, name)
