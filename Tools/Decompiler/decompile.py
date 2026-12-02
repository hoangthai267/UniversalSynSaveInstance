"""Run the pipeline for every proto of a module and print the result."""
from collections import Counter
from dataclasses import dataclass, field

import cfg as cfgmod
import emit
import lift
import structure
from nodes import Function, Return
from reader import Module, Proto


@dataclass
class Stats:
    functions: int = 0
    structured: int = 0
    fallback: int = 0
    failed: int = 0
    unknown_ops: Counter = field(default_factory=Counter)


def _strip_final_return(body: list) -> list:
    if body and isinstance(body[-1], Return) and not body[-1].values:
        return body[:-1]
    return body


def decompile_proto(m: Module, p: Proto, namer: lift.Namer, upnames: list, stats: Stats | None = None) -> Function:
    stats = stats if stats is not None else Stats()
    stats.functions += 1
    if p.error:
        raise lift.LiftError(f"proto {p.id} unreadable: {p.error}")
    g = cfgmod.build_cfg(p)

    def child(pid: int, ups: list) -> Function:
        return decompile_proto(m, m.protos[pid], namer, ups, stats)

    ctx = lift.FnCtx(m, p, g, namer, upnames, child)
    lifted = {b.id: lift.lift_block(ctx, b) for b in g.blocks}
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
