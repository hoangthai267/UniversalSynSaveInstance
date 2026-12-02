"""Failure containment, goto fallback and deep nesting (plan Task 8)."""
import unittest

import opcodes
import reader
from decompile import decompile_module
from fixtures_test import roundtrip
from harness import compile_luau, corrupt_module

SRC = "local function f(a,b) local c = a + b return c end\nprint(f(1,2), 1.5, true, nil, {x=1})\n"


def insn(pc, name, a=0, b=0, c=0, d=0):
    return reader.Insn(pc, opcodes.by_name[name], name, a, b, c, d, 0)


class ContainmentTest(unittest.TestCase):
    def test_deep_nesting(self):
        chain = "local x = select('#', ...)\nif x == 0 then print(0)\n"
        chain += "".join(f"elseif x == {k} then print({k})\n" for k in range(1, 300)) + "end\n"
        nest = "local function n0() return 0 end\n"
        nest += "".join(f"local function n{k}() return n{k - 1}() + 1 end\n" for k in range(1, 3))
        deep = "local d = " + "function() return " * 50 + "7" + " end" * 50 + "\n"
        deep += "local r = d" + "()" * 50 + "\nprint(r, n2())\n"
        roundtrip(self, chain + nest + deep, 1, 1)

    def test_deep_closures_optimized_are_fast(self):
        # at -O2 every level inlines and keeps DUPCLOSUREs of the levels below; each child is decompiled once
        import time
        n = 50  # local function g49() local function g48() ... return g48() end ... (reviewer's probe shape)
        src = "local function outer() " + "".join(f"local function g{k}() " for k in range(n - 1, -1, -1))
        src += "return 1 end " + "".join(f"return g{k}() end " for k in range(n)) + "print(outer())\n"
        t0 = time.perf_counter()
        roundtrip(self, src, 2, 0)
        self.assertLess(time.perf_counter() - t0, 20)

    def test_failed_proto_contained(self):
        m = reader.read_module(corrupt_module(compile_luau(SRC)))
        text, stats = decompile_module(m)
        self.assertIn("decompile failed:", text)
        self.assertIn("print(", text)
        self.assertEqual(stats.failed, 1)

    def test_unreachable_block_is_ignored(self):
        # pc 2 is dead code after an unconditional jump and reads a register nothing defined
        # pc 2-4 form a dead chain: pc 2 branches to pc 4, so pc 3 and pc 4 have a (dead) predecessor
        code = [insn(0, "LOADN", a=1, d=5), insn(1, "JUMP", d=3), insn(2, "JUMPIFNOT", a=7, d=1),
                insn(3, "LOADN", a=6, d=1), insn(4, "RETURN", a=7, b=2), insn(5, "RETURN", a=1, b=2)]
        p = reader.Proto(0, maxstack=8, numparams=0, code=code, sizecode=6)
        text, stats = decompile_module(reader.Module(14, 3, [], [], [p], 0, b"", False))
        self.assertEqual((stats.failed, stats.fallback), (0, 0), text)
        self.assertNotIn("decompile failed", text)

    def test_irreducible_fallback(self):
        # entry jumps into the middle of a two-block cycle: X (pc 1-2) <-> Y (pc 3-4)
        code = [insn(0, "JUMPIF", a=0, d=2), insn(1, "LOADN", a=1, d=1), insn(2, "JUMP", d=0),
                insn(3, "LOADN", a=1, d=2), insn(4, "JUMPIFNOT", a=0, d=-4), insn(5, "RETURN", a=0, b=1)]
        p = reader.Proto(0, maxstack=2, numparams=1, code=code, sizecode=6)
        m = reader.Module(14, 3, [], [], [p], 0, b"", False)
        text, stats = decompile_module(m)
        self.assertIn("-- goto L", text)
        self.assertEqual(stats.fallback, 1)
        self.assertEqual(stats.failed, 0)


if __name__ == "__main__":
    unittest.main()
