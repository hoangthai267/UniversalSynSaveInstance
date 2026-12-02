import re
import unittest

import disasm
import opcodes
import reader
from harness import compile_luau, compile_text

SNIPPETS = [
    "local a, b = ... return a * b + 2 - a / b",
    "print('hi', math.floor(2.5), game.Workspace)",
    "local s = 0 for i = 1, 10, 2 do s += i end print(s)",
    "local up = 1 local function g(x) up = up + x return up end print(g(2))",
    "local t = {1, 2, a = 's', [10] = true} print(t)",
]


def official_ops(text: str) -> list:
    funcs, cur = [], None
    for line in text.splitlines():
        if line.startswith("Function "):
            cur = []
            funcs.append(cur)
            continue
        line = re.sub(r"^L\d+: ", "", line)
        tok = line.split(" ", 1)[0]
        if cur is not None and tok in opcodes.by_name:
            cur.append(tok)
    return funcs


class DisasmTest(unittest.TestCase):
    def test_matches_luau_compile_text(self):
        for src in SNIPPETS:
            with self.subTest(src=src):
                m = reader.read_module(compile_luau(src))
                # luau-compile --text never prints PREPVARARGS
                ours = [[i.name for i in p.code if i.name != "PREPVARARGS"] for p in m.protos]
                self.assertEqual(ours, official_ops(compile_text(src)))
                text = disasm.disasm_module(m)
                self.assertIn("Function 0", text)

    def test_operands(self):
        m = reader.read_module(compile_luau("print(math.floor(2.5))"))
        text = disasm.disasm_proto(m, m.protos[m.main])
        self.assertIn("GETIMPORT R0 ", text)
        self.assertIn("[math.floor]", text)
        self.assertIn("[2.5]", text)

    def test_callfb_formats_like_call(self):
        m = reader.read_module(compile_luau("return"))
        i = reader.Insn(0, opcodes.by_name["CALLFB"], "CALLFB", 2, 3, 4, 0, 0, aux=1)
        self.assertEqual(disasm.format_insn(m, m.protos[0], i), "CALLFB R2 2 3 [1]")

    def test_unknown_op(self):
        m = reader.read_module(compile_luau("return"))
        i = reader.Insn(0, 200, "<?op 200?>", 0, 0, 0, 0, 0)
        self.assertTrue(disasm.format_insn(m, m.protos[0], i).startswith("<?op 200?>"))


if __name__ == "__main__":
    unittest.main()
