"""Regression checks on real functions from the corpus (skipped when BytecodeDump/ is missing)."""
import unittest

import decompile
import emit
import lift
import reader
from harness import CORPUS, check_compiles

# (file name prefix, proto id) of functions that once needed the goto fallback
STRUCTURED = [
    ("0567_", 0),  # many guards jumping to one shared `return`
    ("0569_", 21),  # inlined search: break jumps past an empty loop exit
]


class CorpusTest(unittest.TestCase):
    def test_structured_without_fallback(self):
        if not CORPUS.exists():
            self.skipTest("BytecodeDump missing")
        for prefix, pid in STRUCTURED:
            with self.subTest(prefix, proto=pid):
                f = next(CORPUS.glob(prefix + "*.luauc"))
                m = reader.read_module(f.read_bytes())
                p = m.protos[pid]
                st = decompile.Stats()
                fn = decompile._decompile_proto(m, p, lift.Namer(), [f"u{k}" for k in range(p.nups)], st)
                text = emit.emit_block(fn.body)
                self.assertEqual(st.fallback, 0, text)
                self.assertIsNone(check_compiles(text), text)


if __name__ == "__main__":
    unittest.main()
