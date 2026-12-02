"""Parse Luau bytecode (versions 12-14, Roblox-encoded or raw) into Module/Proto objects."""
import struct
from dataclasses import dataclass, field

import opcodes


class FormatError(Exception):
    pass


@dataclass
class Insn:
    pc: int
    op: int
    name: str
    a: int
    b: int
    c: int
    d: int
    e: int
    aux: int | None = None


@dataclass
class Const:
    kind: str
    value: object = None


@dataclass
class LocVar:
    name: str
    start: int
    end: int
    reg: int


@dataclass
class Proto:
    id: int
    maxstack: int = 0
    numparams: int = 0
    nups: int = 0
    is_vararg: bool = False
    flags: int = 0
    typeinfo: bytes = b""
    code: list = field(default_factory=list)
    k: list = field(default_factory=list)
    children: list = field(default_factory=list)
    linedefined: int = 0
    debugname: str | None = None
    lines: list | None = None
    locvars: list = field(default_factory=list)
    upvalnames: list = field(default_factory=list)
    tail: bytes = b""
    error: str | None = None
    code_offset: int = 0  # absolute byte offset of the first code word
    sizecode: int = 0  # in words, including aux words


@dataclass
class Module:
    version: int
    typesversion: int
    strings: list
    userdata: list
    protos: list
    main: int
    trailer: bytes
    encoded: bool


class _R:
    def __init__(self, b: bytes, p: int = 0, end: int | None = None):
        self.b, self.p, self.end = b, p, len(b) if end is None else end

    def need(self, n: int):
        if self.p + n > self.end:
            raise FormatError(f"read past end at {self.p} (+{n}, limit {self.end})")

    def u8(self) -> int:
        self.need(1)
        self.p += 1
        return self.b[self.p - 1]

    def var(self) -> int:
        r = sh = 0
        while True:
            c = self.u8()
            r |= (c & 127) << sh
            sh += 7
            if c < 128:
                return r

    def unpack(self, fmt: str):
        n = struct.calcsize(fmt)
        self.need(n)
        v = struct.unpack_from(fmt, self.b, self.p)
        self.p += n
        return v

    def raw(self, n: int) -> bytes:
        self.need(n)
        self.p += n
        return self.b[self.p - n:self.p]


def _sign(v: int, bits: int) -> int:
    return v - (1 << bits) if v & (1 << (bits - 1)) else v


def _strref(strings: list, i: int) -> bytes | None:
    if i == 0:
        return None
    if i > len(strings):
        raise FormatError(f"string ref {i} out of range")
    return strings[i - 1]


def _name(strings, i) -> str | None:
    s = _strref(strings, i)
    return None if s is None else s.decode("utf-8", errors="replace")


def _decode_code(words: list, encoded: bool) -> list:
    out, pc = [], 0
    while pc < len(words):
        w = words[pc]
        op = opcodes.decode_op(w & 0xFF, encoded)
        info = opcodes.OPS[op] if op < len(opcodes.OPS) else None
        i = Insn(pc, op, info.name if info else f"<?op {op}?>", (w >> 8) & 0xFF, (w >> 16) & 0xFF,
                 (w >> 24) & 0xFF, _sign(w >> 16, 16), _sign(w >> 8, 24))
        pc += 1
        if info and info.aux:
            if pc >= len(words):
                raise FormatError(f"{info.name} at {i.pc} missing aux word")
            i.aux = words[pc]
            pc += 1
        out.append(i)
    return out


def _read_const(r: _R, strings: list, consts: list) -> Const:
    t = r.u8()
    if t == 0:
        return Const("nil")
    if t == 1:
        return Const("bool", r.u8() != 0)
    if t == 2:
        return Const("number", r.unpack("<d")[0])
    if t == 3:
        return Const("string", _strref(strings, r.var()))
    if t == 4:
        iid = r.unpack("<I")[0]
        idx = [(iid >> 20) & 1023, (iid >> 10) & 1023, iid & 1023][:iid >> 30]
        return Const("import", [consts[j].value for j in idx])
    if t == 5:
        return Const("table", [r.var() for _ in range(r.var())])
    if t == 6:
        return Const("closure", r.var())
    if t == 7:
        return Const("vector", r.unpack("<4f"))
    if t == 8:
        return Const("table_k", [(r.var(), r.unpack("<i")[0]) for _ in range(r.var())])
    raise FormatError(f"unknown constant tag {t}")


def _read_proto(r: _R, pid: int, strings: list, encoded: bool | None) -> Proto:
    p = Proto(pid)
    p.maxstack, p.numparams, p.nups, va, p.flags = r.unpack("5B")
    p.is_vararg = va != 0
    p.typeinfo = r.raw(r.var())
    p.sizecode = r.var()
    p.code_offset = r.p
    p._words = list(r.unpack(f"<{p.sizecode}I"))
    p.k = []
    for _ in range(r.var()):
        p.k.append(_read_const(r, strings, p.k))
    p.children = [r.var() for _ in range(r.var())]
    p.linedefined = r.var()
    p.debugname = _name(strings, r.var())
    if r.u8():
        lg = r.u8()
        rel, acc = [], 0
        for _ in range(p.sizecode):
            acc = (acc + r.u8()) & 0xFF
            rel.append(acc)
        absl, acc = [], 0
        for _ in range(((p.sizecode - 1) >> lg) + 1 if p.sizecode else 0):
            acc += r.unpack("<i")[0]
            absl.append(acc)
        p.lines = [absl[pc >> lg] + rel[pc] for pc in range(p.sizecode)]
    if r.u8():
        for _ in range(r.var()):
            name, start, end = r.var(), r.var(), r.var()
            p.locvars.append(LocVar(_name(strings, name) or "", start, end, r.u8()))
        p.upvalnames = [_name(strings, r.var()) or "" for _ in range(r.var())]
    p.tail = r.raw(r.end - r.p)
    return p


def read_module(data: bytes, encoded: bool | None = None) -> Module:
    try:
        r = _R(data)
        version = r.u8()
        if version == 0:
            raise FormatError("compile error: " + data[1:].decode("utf-8", errors="replace"))
        tv = r.u8()
        if not 12 <= version <= 14:
            raise FormatError(f"unsupported bytecode version {version}")
        strings = [r.raw(r.var()) for _ in range(r.var())]
        userdata = []
        while (idx := r.u8()) != 0:
            userdata.append((idx, _strref(strings, r.var())))
        slices = []
        for pid in range(r.var()):
            size = r.var()
            r.need(size)
            slices.append((pid, r.p, r.p + size))
            r.p += size
        main = r.var()
    except FormatError:
        raise
    except Exception as e:  # noqa: BLE001 - any parse crash is a format error
        raise FormatError(f"{type(e).__name__}: {e}") from e
    if main >= len(slices):
        raise FormatError(f"main proto {main} out of range")

    protos = []
    for pid, start, end in slices:
        try:
            protos.append(_read_proto(_R(data, start, end), pid, strings, encoded))
        except Exception as e:  # noqa: BLE001 - contain failure to this proto
            protos.append(Proto(pid, error=f"{type(e).__name__}: {e}"))

    if encoded is None:
        mw = getattr(protos[main], "_words", None)
        encoded = not (mw and (mw[-1] & 0xFF) == 0x16)
    for p in protos:
        words = p.__dict__.pop("_words", None)
        if words is not None and p.error is None:
            try:
                p.code = _decode_code(words, encoded)
            except Exception as e:  # noqa: BLE001
                p.error = f"{type(e).__name__}: {e}"
    return Module(version, tv, strings, userdata, protos, main, data[r.p:], encoded)
