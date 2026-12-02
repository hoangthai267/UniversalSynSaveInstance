"""Run the pipeline for every proto of a module and print the result."""
from collections import Counter
from dataclasses import dataclass, field

import sys

import cfg as cfgmod
import disasm
import emit
import lift
import structure
from nodes import Comment, Function, Return
from reader import Module, Proto

# ponytail: raised limit for deeply nested source; convert recursive passes to explicit stacks if the corpus hits it
sys.setrecursionlimit(10000)


@dataclass
class Stats:
    functions: int = 0
    structured: int = 0
    fallback: int = 0
    failed: int = 0
    unknown_ops: Counter = field(default_factory=Counter)
    closures: dict = field(default_factory=dict)  # (proto id, upvalue names) -> Function, decompiled once


def _strip_final_return(body: list) -> list:
    if body and isinstance(body[-1], Return) and not body[-1].values:
        return body[:-1]
    return body


def decompile_proto(m: Module, p: Proto, namer: lift.Namer, upnames: list, stats: Stats | None = None) -> Function:
    """Decompile one proto. Never raises: a failure becomes a function whose body is a comment with the disassembly."""
    stats = stats if stats is not None else Stats()
    stats.functions += 1
    for i in p.code:
        if i.name.startswith("<?op"):
            stats.unknown_ops[i.op] += 1
    try:
        return _decompile_proto(m, p, namer, upnames, stats)
    except Exception as e:  # noqa: BLE001 - contain any failure to this function
        stats.failed += 1
        params = [namer.fresh("a") for _ in range(p.numparams)]
        text = f"decompile failed: {type(e).__name__}: {e}\n{disasm.disasm_proto(m, p)}"
        return Function(params, p.is_vararg, [Comment(text)], p.debugname)


def _decompile_proto(m: Module, p: Proto, namer: lift.Namer, upnames: list, stats: Stats) -> Function:
    if p.error:
        raise lift.LiftError(f"proto {p.id} unreadable: {p.error}")
    g = cfgmod.build_cfg(p)

    def child(pid: int, ups: list) -> Function:
        key = (pid, tuple(ups))
        if key not in stats.closures:
            stats.closures[key] = decompile_proto(m, m.protos[pid], namer, ups, stats)
        return stats.closures[key]

    ctx = lift.FnCtx(m, p, g, namer, upnames, child)
    # dead code (blocks the entry cannot reach) is skipped
    live = cfgmod.reachable(g)
    lifted = {b.id: lift.lift_block(ctx, b) if b.id in live else ([], None) for b in g.blocks}
    body, used_fallback = structure.structure_function(ctx, lifted)
    if used_fallback:
        stats.fallback += 1
    else:
        stats.structured += 1
    return Function(ctx.params, p.is_vararg, _strip_final_return(body), p.debugname)


def decompile_module(m: Module) -> tuple:
    stats = Stats()
    fn = decompile_proto(m, m.protos[m.main], lift.Namer(), [], stats)
    return emit.emit_block(fn.body), stats
