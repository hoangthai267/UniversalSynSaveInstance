import unittest

import reader
from harness import CORPUS, compile_luau, corrupt_module, encode_ops

SRC = "local function f(a,b) local c = a + b return c end\nprint(f(1,2), 1.5, true, nil, {x=1})\n"


class ReaderTest(unittest.TestCase):
    def test_compiled_module(self):
        m = reader.read_module(compile_luau(SRC, O=1, g=2))
        self.assertEqual((m.version, m.typesversion, m.encoded, m.trailer), (14, 3, False, b""))
        f = m.protos[0]
        self.assertEqual((f.debugname, f.numparams, f.error), ("f", 2, None))
        self.assertEqual([i.name for i in f.code], ["ADD", "RETURN"])
        self.assertEqual([(l.name, l.reg) for l in f.locvars], [("a", 0), ("b", 1), ("c", 2)])
        main = m.protos[m.main]
        self.assertIn(reader.Const("import", [b"print"]), main.k)
        self.assertIn(reader.Const("number", 1.5), main.k)
        self.assertEqual(main.lines[0], 1)

    def test_aux_words_consume_a_pc(self):
        m = reader.read_module(compile_luau("print(1)", O=1, g=1))
        main = m.protos[m.main]
        self.assertEqual(main.code[0].name, "PREPVARARGS")
        get = main.code[1]
        self.assertEqual((get.name, get.pc), ("GETIMPORT", 1))
        self.assertEqual(main.code[2].pc, 3)
        self.assertEqual(get.aux >> 30, 1)  # import path length 1: "print"

    def test_roblox_encoding_roundtrip(self):
        raw = compile_luau(SRC)
        enc = encode_ops(raw)
        a, b = reader.read_module(raw), reader.read_module(enc)
        self.assertFalse(a.encoded)
        self.assertTrue(b.encoded)
        self.assertEqual([[i.name for i in p.code] for p in a.protos], [[i.name for i in p.code] for p in b.protos])

    def test_bad_version(self):
        with self.assertRaises(reader.FormatError):
            reader.read_module(b"\x05\x03\x00")

    def test_compile_error_blob(self):
        with self.assertRaisesRegex(reader.FormatError, r"^compile error: :44: Expected"):
            reader.read_module(b"\x00:44: Expected '(' here")

    def test_truncated_file(self):
        raw = compile_luau(SRC)
        with self.assertRaises(reader.FormatError):
            reader.read_module(raw[:20])

    def test_corrupt_proto_is_contained(self):
        m = reader.read_module(corrupt_module(compile_luau(SRC)))
        self.assertIsNotNone(m.protos[0].error)
        self.assertIsNone(m.protos[m.main].error)

    def test_corpus_frames(self):
        files = sorted(CORPUS.glob("*.luauc")) if CORPUS.exists() else []
        if not files:
            self.skipTest("BytecodeDump missing")
        bad = []
        for f in files:
            try:
                m = reader.read_module(f.read_bytes())
                errs = [(p.id, p.error) for p in m.protos if p.error]
                if errs or len(m.trailer) not in (0, 24) or not m.encoded:
                    bad.append((f.name, errs[:2], len(m.trailer), m.encoded))
            except reader.FormatError as e:
                if not str(e).startswith("compile error:"):  # source that never compiled has no code
                    bad.append((f.name, str(e)))
        self.assertEqual(bad[:5], [], f"{len(bad)} of {len(files)} corpus files bad")


if __name__ == "__main__":
    unittest.main()
