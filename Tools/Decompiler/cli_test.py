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

    def _rojo_dump(self):
        """A dump folder with a manifest: path segments and class for each file."""
        import json
        src = self.dir / "BytecodeDump"
        src.mkdir()
        entries = [
            ("0001_a.luauc", ["ReplicatedStorage", "Shared", "Util"], "ModuleScript"),
            ("0002_b.luauc", ["ReplicatedStorage", "Shared", "Util", "Child"], "ModuleScript"),
            ("0003_c.luauc", ["StarterPlayer", "StarterPlayerScripts", "Main"], "LocalScript"),
            ("0004_d.luauc", ["Workspace", "Door", "Script"], "Script"),
            ("0005_e.luauc", ["Workspace", "Door", "Script"], "Script"),  # same-name sibling
            ("0006_f.luauc", ["ReplicatedStorage", "_Index", "pkg_1.2.0", "a:b?"], "ModuleScript"),
            ("0007_g.luauc", ["SomePlayer", "Animate"], "LocalScript"),  # a character outside any service
        ]
        with open(src / "_manifest.jsonl", "w", encoding="utf-8") as f:
            for name, path, cls in entries:
                (src / name).write_bytes(compile_luau(f"return '{name}'"))
                f.write(json.dumps({"file": name, "path": path, "class": cls}) + "\n")
        return src

    def test_rojo_layout(self):
        src = self._rojo_dump()
        out = self.dir / "out"
        code, text = run([str(src), "-o", str(out), "--layout", "rojo"])
        self.assertEqual(code, 0)
        files = sorted(p.relative_to(out).as_posix() for p in out.rglob("*.luau"))
        self.assertEqual(files, [
            "ReplicatedStorage/Shared/Util/Child.luau",
            "ReplicatedStorage/Shared/Util/init.luau",
            "ReplicatedStorage/_Index/pkg_1.2.0/a_b_.luau",
            "SomePlayer/Animate.client.luau",
            "StarterPlayer/StarterPlayerScripts/Main.client.luau",
            "Workspace/Door/Script (2).server.luau",
            "Workspace/Door/Script.server.luau",
        ])
        head = (out / "ReplicatedStorage/Shared/Util/init.luau").read_text(encoding="utf-8").splitlines()[:2]
        self.assertEqual(head, ["-- source: 0001_a.luauc", "-- instance: ReplicatedStorage.Shared.Util (ModuleScript)"])
        self.assertIn("files 7  ok 7", text)

    def test_rojo_project_file(self):
        import json
        out = self.dir / "out"
        run([str(self._rojo_dump()), "-o", str(out), "--layout", "rojo"])
        proj = json.loads((out / "default.project.json").read_text(encoding="utf-8"))
        self.assertEqual(proj["name"], "BytecodeDump")
        self.assertEqual(proj["tree"]["$className"], "DataModel")
        self.assertEqual(proj["tree"]["ReplicatedStorage"], {"$className": "ReplicatedStorage", "$path": "ReplicatedStorage"})
        self.assertEqual(sorted(k for k in proj["tree"] if not k.startswith("$")),
                         ["ReplicatedStorage", "StarterPlayer", "Workspace"])

    def test_rojo_needs_manifest(self):
        src = self.dir / "in"
        src.mkdir()
        (src / "x.luauc").write_bytes(compile_luau("print(1)"))
        code, _ = run([str(src), "--layout", "rojo"])
        self.assertEqual(code, 2)

    def test_missing_input(self):
        code, _ = run([str(self.dir / "nope")])
        self.assertEqual(code, 2)


if __name__ == "__main__":
    unittest.main()
