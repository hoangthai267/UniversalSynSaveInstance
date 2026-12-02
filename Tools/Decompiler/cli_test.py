import base64
import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

import cli
from harness import compile_luau

FIX = Path(__file__).parent / "fixtures"


def run(argv):
    buf = io.StringIO()
    with redirect_stdout(buf):
        code = cli.main(argv)
    return code, buf.getvalue()


class CliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_folder_input(self):
        src = self.dir / "in"
        src.mkdir()
        (src / "0001_calls.luauc").write_bytes(compile_luau((FIX / "calls.luau").read_text()))
        (src / "0002_loops.luauc").write_bytes(compile_luau((FIX / "loops.luau").read_text()))
        (src / "0003_bad.luauc").write_bytes(b"\x99garbage")
        out = self.dir / "out"
        code, text = run([str(src), "-o", str(out)])
        self.assertEqual(code, 0)
        self.assertEqual(sorted(p.name for p in out.glob("*.luau")),
                         ["0001_calls.luau", "0002_loops.luau", "0003_bad.luau"])
        self.assertIn("files 3  ok 2  partial 0  failed 1", text)
        self.assertIn("files 3  ok 2  partial 0  failed 1", (out / "_summary.txt").read_text())
        head = (out / "0001_calls.luau").read_text(encoding="utf-8").splitlines()[:3]
        self.assertEqual(head, ["-- source: 0001_calls.luauc", "-- luau bytecode v14, 4 functions",
                                "-- decompiled by Tools/Decompiler"])
        self.assertIn("-- failed:", (out / "0003_bad.luau").read_text())

    def test_default_output_folder(self):
        src = self.dir / "dump"
        src.mkdir()
        (src / "a.luauc").write_bytes(compile_luau("print(1)"))
        run([str(src)])
        self.assertTrue((self.dir / "dump_decompiled" / "a.luau").exists())

    def test_request_log(self):
        b64 = base64.b64encode(compile_luau("print('hi')")).decode()
        body = f'==== request POST https://example/decompile\n  header content-type application/json\n  body: {{"script":"{b64}"}}\n'
        log = self.dir / "log.txt"
        log.write_text(body * 3)
        out = self.dir / "out"
        run([str(log), "-o", str(out)])
        files = list(out.glob("blob_*.luau"))
        self.assertEqual(len(files), 1)
        self.assertIn('print("hi")', files[0].read_text())

    def test_only_and_disasm(self):
        src = self.dir / "in"
        src.mkdir()
        (src / "x_calls.luauc").write_bytes(compile_luau((FIX / "calls.luau").read_text()))
        (src / "y_tables.luauc").write_bytes(compile_luau((FIX / "tables.luau").read_text()))
        out = self.dir / "out"
        run([str(src), "-o", str(out), "--only", "*calls*", "--disasm"])
        self.assertEqual(sorted(p.name for p in out.iterdir() if p.name != "_summary.txt"),
                         ["x_calls.disasm.txt", "x_calls.luau"])

    def test_missing_input(self):
        code, _ = run([str(self.dir / "nope")])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
