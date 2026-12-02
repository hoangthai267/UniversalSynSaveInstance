"""Readable disassembly in a format close to `luau-compile --text`."""
from reader import Const, Insn, Module, Proto

_JUMP_D = {"JUMP", "JUMPBACK", "JUMPIF", "JUMPIFNOT", "JUMPIFEQ", "JUMPIFLE", "JUMPIFLT", "JUMPIFNOTEQ",
           "JUMPIFNOTLE", "JUMPIFNOTLT", "FORNPREP", "FORNLOOP", "FORGLOOP", "FORGPREP_INEXT",
           "FORGPREP_NEXT", "FORGPREP", "JUMPXEQKNIL", "JUMPXEQKB", "JUMPXEQKN", "JUMPXEQKS"}
_FASTCALL_C = {"FASTCALL", "FASTCALL1", "FASTCALL2", "FASTCALL2K", "FASTCALL3", "FASTPCALL"}
_K_D = {"LOADK", "GETIMPORT", "DUPTABLE", "DUPCLOSURE"}
_K_C = {"ADDK", "SUBK", "MULK", "DIVK", "MODK", "POWK", "IDIVK", "ANDK", "ORK", "GETTABLEKS", "SETTABLEKS",
        "NAMECALL", "GETGLOBAL", "SETGLOBAL"}
_RRR = {"ADD", "SUB", "MUL", "DIV", "MOD", "POW", "IDIV", "AND", "OR", "GETTABLE", "SETTABLE", "CONCAT"}
_RR = {"MOVE", "NOT", "MINUS", "LENGTH"}


def const_text(c: Const | None) -> str:
    if c is None:
        return "?"
    if c.kind == "string":
        return repr(c.value.decode("utf-8", errors="replace"))
    if c.kind == "import":
        return ".".join(s.decode("utf-8", errors="replace") for s in c.value)
    if c.kind == "number":
        return str(int(c.value)) if c.value.is_integer() and abs(c.value) < 2 ** 53 else repr(c.value)
    if c.kind in ("nil", "bool"):
        return {None: "nil", True: "true", False: "false"}[c.value]
    return f"{c.kind}:{c.value}"


def _k(p: Proto, idx: int) -> str:
    return const_text(p.k[idx]) if 0 <= idx < len(p.k) else "?"


def format_insn(m: Module, p: Proto, i: Insn) -> str:
    n = i.name
    if n.startswith("<?op"):
        return f"{n} A={i.a} B={i.b} C={i.c}"
    if n in _JUMP_D:
        extra = ""
        if n in ("JUMPIFEQ", "JUMPIFLE", "JUMPIFLT", "JUMPIFNOTEQ", "JUMPIFNOTLE", "JUMPIFNOTLT"):
            extra = f" R{i.aux}"
        elif n.startswith("JUMPXEQK") and i.aux is not None:
            not_ = " NOT" if i.aux >> 31 else ""
            kv = "" if n == "JUMPXEQKNIL" else (f" {bool(i.aux & 1)}".lower() if n == "JUMPXEQKB"
                                               else f" K{i.aux & 0xFFFFFF} [{_k(p, i.aux & 0xFFFFFF)}]")
            extra = kv + not_
        elif n == "FORGLOOP":
            extra = f" {i.aux & 0xFF}" + (" [inext]" if i.aux >> 31 else "")
        a = "" if n in ("JUMP", "JUMPBACK") else f"R{i.a} "
        return f"{n} {a}L{i.pc + 1 + i.d}{extra}".replace(f"{n}  ", f"{n} ")
    if n == "JUMPX":
        return f"JUMPX L{i.pc + 1 + i.e}"
    if n in _FASTCALL_C:
        return f"{n} {i.a} L{i.pc + 1 + i.c}"
    if n == "LOADN":
        return f"LOADN R{i.a} {i.d}"
    if n == "LOADB":
        return f"LOADB R{i.a} {i.b}" + (f" +{i.c}" if i.c else "")
    if n == "LOADNIL":
        return f"LOADNIL R{i.a}"
    if n in _K_D:
        return f"{n} R{i.a} K{i.d} [{_k(p, i.d)}]"
    if n == "LOADKX":
        return f"LOADKX R{i.a} K{i.aux} [{_k(p, i.aux)}]"
    if n in ("GETGLOBAL", "SETGLOBAL"):
        return f"{n} R{i.a} K{i.aux} [{_k(p, i.aux)}]"
    if n in ("GETTABLEKS", "SETTABLEKS", "NAMECALL"):
        return f"{n} R{i.a} R{i.b} K{i.aux} [{_k(p, i.aux)}]"
    if n in _K_C:
        return f"{n} R{i.a} R{i.b} K{i.c} [{_k(p, i.c)}]"
    if n in ("SUBRK", "DIVRK"):
        return f"{n} R{i.a} K{i.b} [{_k(p, i.b)}] R{i.c}"
    if n in _RRR:
        return f"{n} R{i.a} R{i.b} R{i.c}"
    if n in _RR:
        return f"{n} R{i.a} R{i.b}"
    if n in ("GETTABLEN", "SETTABLEN"):
        return f"{n} R{i.a} R{i.b} {i.c + 1}"
    if n in ("GETUPVAL", "SETUPVAL"):
        return f"{n} R{i.a} U{i.b}"
    if n == "NEWCLOSURE":
        return f"NEWCLOSURE R{i.a} P{i.d}"
    if n == "CAPTURE":
        return f"CAPTURE {['VAL', 'REF', 'UPVAL'][i.a] if i.a < 3 else i.a} {'U' if i.a == 2 else 'R'}{i.b}"
    if n == "CALL":
        return f"CALL R{i.a} {i.b - 1} {i.c - 1}"
    if n == "CALLFB":
        return f"CALLFB R{i.a} {i.b - 1} {i.c - 1} [{i.aux}]"
    if n == "RETURN":
        return f"RETURN R{i.a} {i.b - 1}"
    if n == "NEWTABLE":
        return f"NEWTABLE R{i.a} {(1 << (i.b - 1)) if i.b else 0} {i.aux}"
    if n == "SETLIST":
        return f"SETLIST R{i.a} R{i.b} {i.c - 1} [{i.aux}]"
    if n == "GETVARARGS":
        return f"GETVARARGS R{i.a} {i.b - 1}"
    if n == "PREPVARARGS":
        return f"PREPVARARGS {i.a}"
    if n == "CLOSEUPVALS":
        return f"CLOSEUPVALS R{i.a}"
    return f"{n} {i.a} {i.b} {i.c}" + (f" aux={i.aux:#x}" if i.aux is not None else "")


def disasm_proto(m: Module, p: Proto) -> str:
    if p.error:
        return f"-- proto {p.id} unreadable: {p.error}"
    targets = set()
    for i in p.code:
        if i.name in _JUMP_D:
            targets.add(i.pc + 1 + i.d)
        elif i.name == "JUMPX":
            targets.add(i.pc + 1 + i.e)
    out = []
    for i in p.code:
        label = f"L{i.pc}: " if i.pc in targets else ""
        out.append(label + format_insn(m, p, i))
    return "\n".join(out)


def disasm_module(m: Module) -> str:
    parts = [f"Function {p.id} ({p.debugname or '??'}):\n{disasm_proto(m, p)}" for p in m.protos]
    return "\n\n".join(parts) + "\n"
