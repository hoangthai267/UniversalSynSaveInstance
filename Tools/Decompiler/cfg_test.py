import unittest

import cfg
import reader
from harness import compile_luau


def main_cfg(src: str, O: int = 1) -> tuple:
    m = reader.read_module(compile_luau("local x, a, b, c, f, g = ...\n" + src, O=O, g=2))
    p = m.protos[m.main]
    return p, cfg.build_cfg(p)


class CfgTest(unittest.TestCase):
    def test_if_else_diamond(self):
        p, g = main_cfg("if x then a() else b() end c()")
        self.assertEqual(len(g.blocks), 4)
        join = next(b for b in g.blocks if len(b.preds) == 2)
        self.assertEqual(g.idom[join.id], g.entry)
        self.assertEqual(g.ipdom[g.entry], join.id)
        entry = g.blocks[g.entry]
        self.assertEqual(entry.insns[-1].name, "JUMPIFNOT")
        self.assertEqual(entry.succs[0], entry.id + 1)  # fallthrough first

    def test_while_backedge(self):
        p, g = main_cfg("while x do a() end")
        back = [(b.id, s) for b in g.blocks for s in b.succs if cfg.dominates(g, s, b.id)]
        self.assertEqual(len(back), 1)

    def test_fastcall_not_split(self):
        p, g = main_cfg("print(math.abs(x))", O=2)
        self.assertEqual(len(g.blocks), 1)

    def test_return_block_postdominated_by_exit(self):
        p, g = main_cfg("if x then return 1 end a()")
        ret = next(b for b in g.blocks if b.insns[-1].name == "RETURN" and b.id != len(g.blocks) - 1)
        self.assertIsNone(g.ipdom[ret.id])
        self.assertIsNone(g.ipdom[g.entry])

    def test_liveness(self):
        p, g = main_cfg("local y = f() if g() then print(y) end")
        y_reg = next(l.reg for l in p.locvars if l.name == "y")
        self.assertIn(y_reg, g.live_out[g.entry])

    def test_regs_read_call_ranges(self):
        i = reader.Insn(0, 21, "CALL", 3, 3, 2, 0, 0)
        self.assertEqual(cfg.regs_read(i), {3, 4, 5})
        self.assertEqual(cfg.regs_written(i), {3})
        multret = reader.Insn(0, 21, "CALL", 3, 0, 1, 0, 0)
        self.assertEqual(cfg.regs_read(multret, top=6), {3, 4, 5, 6})


if __name__ == "__main__":
    unittest.main()
