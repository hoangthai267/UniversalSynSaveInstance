"""Behavior round-trip: compile fixture, decompile, recompile and run; stdout must match the original."""
import unittest
from pathlib import Path

import reader
from decompile import decompile_module
from harness import check_compiles, compile_luau, run_luau

FIXTURES = sorted((Path(__file__).parent / "fixtures").glob("*.luau"))
LEVELS = [(1, 1), (2, 0)]


def roundtrip(case: unittest.TestCase, src: str, O: int, g: int, allow_fallback: bool = False):
    text, stats = decompile_module(reader.read_module(compile_luau(src, O, g)))
    err = check_compiles(text)
    case.assertIsNone(err, f"output does not compile:\n{err}\n---\n{text}")
    case.assertEqual(run_luau(text), run_luau(src), f"behavior differs\n---\n{text}")
    case.assertEqual(stats.failed, 0, text)
    if not allow_fallback:
        case.assertEqual(stats.fallback, 0, text)
    return text, stats


class FixturesTest(unittest.TestCase):
    def test_fixtures(self):
        self.assertTrue(FIXTURES)
        for f in FIXTURES:
            src = f.read_text(encoding="utf-8")
            for O, g in LEVELS:
                with self.subTest(f.name, O=O, g=g):
                    roundtrip(self, src, O, g)


if __name__ == "__main__":
    unittest.main()
