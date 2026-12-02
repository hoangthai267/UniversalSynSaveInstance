import unittest

from emit import emit_block, emit_expr
from harness import check_compiles, run_luau
from nodes import (BinOp, Bool, Call, CallStmt, Function, If, Index, Local, Name, Number, Paren, Return, String, Table,
                   UnOp, Vararg)

a, b, c = Name("a"), Name("b"), Name("c")


class EmitTest(unittest.TestCase):
    def test_precedence(self):
        self.assertEqual(emit_expr(BinOp("*", BinOp("+", a, b), c)), "(a + b) * c")
        self.assertEqual(emit_expr(BinOp("+", a, BinOp("*", b, c))), "a + b * c")
        self.assertEqual(emit_expr(BinOp("..", a, BinOp("..", b, c))), "a .. b .. c")
        self.assertEqual(emit_expr(BinOp("..", BinOp("..", a, b), c)), "(a .. b) .. c")
        self.assertEqual(emit_expr(BinOp("-", a, BinOp("-", b, c))), "a - (b - c)")
        self.assertEqual(emit_expr(BinOp("^", a, BinOp("^", b, c))), "a ^ b ^ c")
        self.assertEqual(emit_expr(UnOp("-", BinOp("^", a, b))), "-a ^ b")
        self.assertEqual(emit_expr(BinOp("^", UnOp("-", a), b)), "(-a) ^ b")
        self.assertEqual(emit_expr(UnOp("not", BinOp("==", a, b))), "not (a == b)")
        self.assertEqual(emit_expr(UnOp("-", UnOp("-", a))), "- -a")

    def test_string_escapes(self):
        e = emit_expr(String(b'a"\n\x00\xff'))
        self.assertEqual(e, '"a\\"\\n\\000\\255"')
        src = f"print(#{e}, {e} == 'a\"\\n\\0\\255')"
        self.assertIsNone(check_compiles(src))
        self.assertEqual(run_luau(src).strip(), "5\ttrue")

    def test_keyword_keys(self):
        self.assertEqual(emit_expr(Index(Name("t"), String(b"end"))), 't["end"]')
        self.assertEqual(emit_expr(Index(Name("t"), String(b"a-b"))), 't["a-b"]')
        self.assertEqual(emit_expr(Index(Name("t"), String(b"x"))), "t.x")
        self.assertEqual(emit_expr(Index(Name("t"), Number(1))), "t[1]")
        self.assertEqual(emit_expr(Table([], [(String(b"for"), Number(1)), (String(b"ok"), Bool(True))])),
                         '{["for"] = 1, ok = true}')

    def test_method_call_and_call_on_literal(self):
        self.assertEqual(emit_expr(Call(Name("o"), [Number(1)], method="Fire")), "o:Fire(1)")
        self.assertEqual(emit_expr(Call(Index(String(b"x"), String(b"rep")), [Number(2)])), '("x").rep(2)')
        self.assertEqual(emit_expr(Call(Function(["x"], False, [Return([Name("x")])]), [Number(1)])),
                         "(function(x)\n\treturn x\nend)(1)")

    def test_elseif(self):
        s = If(a, [CallStmt(Call(Name("f"), []))], [If(b, [CallStmt(Call(Name("g"), []))], [])])
        self.assertEqual(emit_block([s]), "if a then\n\tf()\nelseif b then\n\tg()\nend\n")

    def test_return_not_last_is_wrapped(self):
        from nodes import Break, Label
        out = emit_block([Return([a]), Label("L1"), CallStmt(Call(Name("f"), [])), Break(), CallStmt(Call(b, []))])
        self.assertEqual(out, "do\n\treturn a\nend\n-- ::L1::\nf()\ndo\n\tbreak\nend\nb()\n")
        self.assertEqual(emit_block([CallStmt(Call(b, [])), Return([])]), "b()\nreturn\n")

    def test_paren_call_at_block_start_has_no_semicolon(self):
        stmt = CallStmt(Call(Index(Paren(Vararg()), String(b"f")), []))
        self.assertEqual(emit_block([stmt]), "(...).f()\n")
        self.assertEqual(emit_block([CallStmt(Call(Name("g"), [])), stmt]), "g()\n;(...).f()\n")

    def test_numbers(self):
        self.assertEqual(emit_expr(Number(3.0)), "3")
        self.assertEqual(emit_expr(Number(-2.0)), "-2")
        self.assertEqual(emit_expr(Number(0.1)), "0.1")
        self.assertEqual(emit_expr(Number(float("inf"))), "math.huge")
        self.assertEqual(emit_expr(Number(float("-inf"))), "-math.huge")
        self.assertEqual(emit_expr(Number(float("nan"))), "0 / 0")
        self.assertEqual(emit_expr(BinOp("^", Number(-2.0), a)), "(-2) ^ a")

    def test_function_and_local(self):
        fn = Function(["x"], True, [Return([BinOp("+", Name("x"), Number(1))])])
        out = emit_block([Local(["f"], [fn]), Local(["y"], [])])
        self.assertEqual(out, "local f = function(x, ...)\n\treturn x + 1\nend\nlocal y\n")


if __name__ == "__main__":
    unittest.main()
