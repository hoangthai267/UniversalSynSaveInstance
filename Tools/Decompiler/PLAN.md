# Luau Bytecode Decompiler Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build an offline Python tool that turns Roblox Luau v14 bytecode (`BytecodeDump/*.luauc`) into readable Luau source.

**Architecture:** The tool is a one-way pipeline: reader → opcodes/disasm → CFG → lift (register IR) → structure (AST) → emit (text). Each stage is one module in `Tools/Decompiler/`. A failure is contained to the proto it happens in, so the other protos in the file still decompile. The official `luau-compile` serves as the test oracle, and `luau` runs fixtures to check that behavior is unchanged.

**Tech Stack:** Python 3.13 stdlib only (`dataclasses`, `struct`, `unittest`, `argparse`, `base64`, `hashlib`, `fnmatch`). Dev tools: `Tools/Decompiler/bin/luau-compile.exe`, `luau.exe` (Luau 0.748, gitignored).

**Spec:** `Tools/Decompiler/SPEC.md`

## Global Constraints

- Standard library only. Do not add third-party packages.
- Every module lives directly in `Tools/Decompiler/` and imports its siblings by bare name (`import reader`). Do not use the name `ast.py`, which would shadow the stdlib module. AST nodes go in `nodes.py`.
- Test files are named `*_test.py`, because the repo `.gitignore` ignores `test*.*`. Run all tests with: `python -m unittest discover -s Tools/Decompiler -p "*_test.py"`.
- When `Tools/Decompiler/bin/luau-compile.exe` or `BytecodeDump/` is missing, tests that need them call `skipTest`. They do not fail.
- Header values: `version == 14`, `typesversion == 3`. The reader accepts versions 12 to 14 and rejects all others with `FormatError`.
- Roblox opcode encoding: `op = (byte * 203) & 0xFF`.
- Output: `X.luauc` becomes `X.luau`. A blob from the request log becomes `blob_<sha1-8>.luau`. The default output folder is `<input>_decompiled/`. The summary goes to `<outdir>/_summary.txt`.
- Failure text: a proto that fails is written as `--[[ decompile failed: <reason> ]]` followed by its disassembly. An unknown opcode is written as `<?op N?>`.
- Corpus targets: `failed 0`, and goto fallback in less than 0.5% of functions.

## Review Focus

1. **Strings with bytes that cannot be printed** (`\0`, quotes, newlines, bytes ≥ 0x80 that are not UTF-8). The output must compile, and the string must round-trip byte for byte. Tested in Task 4 (`emit_test.test_string_escapes`).
2. **Table keys that are Luau keywords or not identifiers** (`t["end"]`, `t["a-b"]`, `{["for"]=1}`). These must not be written as `t.end`. Tested in Task 4 (`emit_test.test_keyword_keys`).
3. **One register written in both arms of a branch** (`local x; if c then x=1 else x=2 end print(x)`). The local must be declared before the `if`, not inside one arm. Tested in Task 6 (fixture `branch_assign.luau`).
4. **Swaps and multiple assignment** (`a, b = b, a`, and `MOVE` chains that read a register after it has been overwritten). The output must behave the same as the original. Tested in Task 5 (fixture `swap.luau`).
5. **Deep nesting** (an `elseif` chain with 300 branches, closures nested 50 deep). The tool must not raise `RecursionError`. Tested in Task 8 (`fixtures_test.test_deep_nesting`).

---

### Task 1: Opcode table and bytecode reader

**Files:**
- Create: `Tools/Decompiler/opcodes.py`
- Create: `Tools/Decompiler/reader.py`
- Create: `Tools/Decompiler/testutil.py` (test helpers shared by later tasks)
- Test: `Tools/Decompiler/reader_test.py`

**Interfaces:**
- Produces in `opcodes.py`:
  - `OpInfo(name: str, fmt: str, aux: bool)`. `fmt` is one of `"ABC"`, `"AD"`, `"E"`.
  - `OPS: list[OpInfo]`, indexed by opcode, entries 0 to 94.
  - `by_name: dict[str, int]`.
  - `decode_op(byte: int, encoded: bool) -> int`.
- Produces in `reader.py`, all dataclasses:
  - `Insn(pc: int, op: int, name: str, a: int, b: int, c: int, d: int, e: int, aux: int | None)`. `pc` is a word index. A jump goes to `pc + 1 + d`, or to `pc + 1 + e` for `JUMPX`.
  - `Const(kind: str, value)`. `kind` is one of `nil`, `bool`, `number`, `string` (value is `bytes`), `import` (value is `list[bytes]`, the dotted path), `table` (value is `list[int]`, the key const indices), `table_k` (value is `list[tuple[int, int]]`), `closure` (value is a proto id), `vector` (value is `tuple[float, ...]`), `unknown` (value is the tag).
  - `LocVar(name: str, start: int, end: int, reg: int)`.
  - `Proto(id, maxstack, numparams, nups, is_vararg: bool, flags, typeinfo: bytes, code: list[Insn], k: list[Const], children: list[int], linedefined, debugname: str | None, lines: list[int] | None, locvars: list[LocVar], upvalnames: list[str], tail: bytes, error: str | None)`.
  - `Module(version, typesversion, strings: list[bytes], userdata: list[tuple[int, bytes]], protos: list[Proto], main: int, trailer: bytes, encoded: bool)`.
  - `class FormatError(Exception)`.
  - `read_module(data: bytes, encoded: bool | None = None) -> Module`.
- Produces in `testutil.py`:
  - `BIN: Path`. `CORPUS: Path` (the repo's `BytecodeDump/`).
  - `compile_luau(src: str, O: int = 1, g: int = 1) -> bytes`. Runs `luau-compile --binary -O{O} -g{g}` on a temporary file. When the tool is missing, it raises `unittest.SkipTest`.
  - `compile_text(src: str, O=1, g=1) -> str`. Same, but with `--text`.

Format facts. Write these exactly, because they are not in the public docs.
- Top level: `u8 version`, `u8 typesversion`, then the string table: varint count, then for each string a varint length and the bytes. String refs are 1-based, and 0 means none. Next is the userdata remap: repeat `u8 idx` until `idx == 0`, and each nonzero idx is followed by a varint string ref. Then come a varint proto count, the protos, a varint main id, and the trailer (all remaining bytes, 24 in Roblox dumps and 0 from `luau-compile`).
- Each proto starts with a varint byte size `S`. The proto parser runs on exactly that slice. Fields in order:
  - `u8 maxstack`, `u8 numparams`, `u8 nups`, `u8 is_vararg`, `u8 flags`
  - `varint typesize` and the typeinfo bytes
  - `varint sizecode` and `u32 × sizecode`
  - `varint sizek` and the constants
  - `varint sizep` and a varint child id for each child
  - `varint linedefined`, `varint debugname` (a string ref)
  - `u8 haslineinfo`. If it is set: `u8 lg`, then `sizecode` u8 deltas (`acc = (acc + b) & 0xFF`), then `((sizecode-1) >> lg) + 1` i32 deltas (`acc32 += v`). The line of `pc` is `abs[pc >> lg] + rel[pc]`.
  - `u8 hasdebuginfo`. If it is set: varint locvar count, and for each locvar `varint name, varint startpc, varint endpc, u8 reg`. Then a varint upvalue name count, and for each a varint name.
  - Any bytes left in the slice go to `Proto.tail` (2 bytes in 0.748 output).
- If the proto parser raises, or reads past the end of its slice, set `Proto.error` and continue with the next slice.
- Constants:
  - tag 0 is nil.
  - tag 1: `u8`.
  - tag 2: `f64`.
  - tag 3: varint string ref.
  - tag 4: `u32` import id. The count is `id >> 30`. The constant indices are `(id >> 20) & 1023`, `(id >> 10) & 1023` and `id & 1023`, taken in that order up to the count. Each one names a string constant.
  - tag 5: varint n, then n varint key const indices.
  - tag 6: varint proto id.
  - tag 7: `4 × f32`.
  - tag 8: varint n, then n pairs of (varint key const index, i32 value const index).
  - Any other tag raises, which fails only that proto.
- Instruction fields:
  - `op = decode_op(w & 0xFF)`
  - `a = (w >> 8) & 0xFF`, `b = (w >> 16) & 0xFF`, `c = (w >> 24) & 0xFF`
  - `d = sign16(w >> 16)`, `e = sign24(w >> 8)`
  - `aux` is the next word, not decoded, and it uses up one pc.
- Opcodes with `fmt == "AD"`: LOADN, LOADK, GETIMPORT, NEWCLOSURE, JUMP, JUMPBACK, JUMPIF, JUMPIFNOT, JUMPIFEQ, JUMPIFLE, JUMPIFLT, JUMPIFNOTEQ, JUMPIFNOTLE, JUMPIFNOTLT, DUPTABLE, FORNPREP, FORNLOOP, FORGLOOP, FORGPREP_INEXT, FORGPREP_NEXT, FORGPREP, DUPCLOSURE, JUMPXEQKNIL, JUMPXEQKB, JUMPXEQKN, JUMPXEQKS.
- Opcodes with `fmt == "E"`: JUMPX.
- All other opcodes use `ABC`.
- The opcode names, the order of indices 0 to 94, and the set of opcodes with an aux word are listed in SPEC "Bytecode format facts" and in Luau's `Common/include/Luau/Bytecode.h`. Copy them in order, with index 69 as `COVERAGE`.
- `encoded=None` means auto-detect. The file is encoded if the last word of the main proto's code has low byte `0x82` (RETURN encoded). It is raw if that byte is `0x16`. Otherwise it is assumed encoded.

- [ ] **Step 1: Write the failing tests in `reader_test.py`**

```python
SRC = "local function f(a,b) local c = a + b return c end\nprint(f(1,2), 1.5, true, nil, {x=1})\n"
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
def test_roblox_encoding_roundtrip(self):
    raw = compile_luau(SRC)
    enc = encode_ops(raw)   # helper in test: re-encodes every op byte with (op*227)&0xFF, using a raw read to find word offsets
    a, b = reader.read_module(raw), reader.read_module(enc)
    self.assertTrue(b.encoded)
    self.assertEqual([[i.name for i in p.code] for p in a.protos], [[i.name for i in p.code] for p in b.protos])
def test_bad_version(self):
    with self.assertRaises(reader.FormatError): reader.read_module(b"\x05\x03\x00")
def test_corrupt_proto_is_contained(self):
    # flip a byte inside proto 0's constant area so its parse fails; main must still parse
    ...  # build by compiling SRC, then setting proto 0's sizek byte to 0x7F
    self.assertIsNotNone(m.protos[0].error); self.assertIsNone(m.protos[m.main].error)
def test_corpus_frames(self):
    # skip if CORPUS missing; for each file: no FormatError, all protos error is None, len(trailer) in (0, 24)
```

- [ ] **Step 2: Run the tests and check that they fail.** Run `python -m unittest discover -s Tools/Decompiler -p "reader_test.py"`. Expected: `ModuleNotFoundError: No module named 'reader'`.
- [ ] **Step 3: Implement `opcodes.py`, `testutil.py` and `reader.py`** to match the interfaces and format facts above.
- [ ] **Step 4: Run the tests and check that they pass.** Same command. Expected: `OK`, and `test_corpus_frames` checks 2396 files. If any proto in the corpus fails, print its file name and the constant tag or offset. The usual fix is a constant tag that is still missing. Add it in the same way as tags 5 and 8.
- [ ] **Step 5: Commit.** `git add Tools/Decompiler/{opcodes,reader,testutil,reader_test}.py`, then `git commit -m "feat(decompiler): bytecode reader and opcode table"`.

---

### Task 2: Disassembler

**Files:**
- Create: `Tools/Decompiler/disasm.py`
- Test: `Tools/Decompiler/disasm_test.py`

**Interfaces:**
- Consumes: `reader.Module`, `reader.Proto`, `reader.Insn`.
- Produces:
  - `format_insn(m: Module, p: Proto, i: Insn) -> str`. The format is `NAME Ra Rb Rc`, `NAME Ra Kd [value]`, `JUMP L<n>`, and similar. It writes `<?op N?>` for an unknown op.
  - `disasm_proto(m, p) -> str`.
  - `disasm_module(m) -> str`. It gives one `Function <id> (<debugname or ??>):` section per proto.

- [ ] **Step 1: Write the failing test.** `test_matches_luau_compile_text`: compile 5 snippets with `compile_luau` (arithmetic, a call with an import, a numeric for, a closure with a captured upvalue, a table literal). Take the opcode name sequence for each function from `compile_text(...)`: keep the lines whose first token is in `opcodes.by_name`, after removing a leading `L\d+: `. Assert that it equals `[i.name for i in p.code]`, function by function. `test_unknown_op`: build an `Insn` with `op=200` and assert that `format_insn` returns text starting with `<?op 200?>`.
- [ ] **Step 2: Run it and check that it fails** (`No module named 'disasm'`).
- [ ] **Step 3: Implement `disasm.py`.** Constants print as Luau literals. Imports print dotted. Jumps print `L<target pc>`.
- [ ] **Step 4: Run it and check that it passes.**
- [ ] **Step 5: Commit** with `feat(decompiler): disassembler`.

---

### Task 3: CFG, dominators and liveness

**Files:**
- Create: `Tools/Decompiler/cfg.py`
- Test: `Tools/Decompiler/cfg_test.py`

**Interfaces:**
- Consumes: `reader.Proto`, `reader.Insn`.
- Produces:
  - `Block(id: int, start: int, end: int, insns: list[Insn], succs: list[int], preds: list[int])`. `succs[0]` is the fallthrough or not-taken edge, and `succs[1]` is the taken edge.
  - `CFG(blocks: list[Block], entry: int, idom: dict[int, int], ipdom: dict[int, int | None], live_in: dict[int, set[int]], live_out: dict[int, set[int]])`.
  - `build_cfg(p: Proto) -> CFG`.
  - `dominates(cfg, a, b) -> bool`.
  - `regs_read(i: Insn) -> set[int]` and `regs_written(i: Insn) -> set[int]`. Both include the register ranges of CALL, RETURN, SETLIST, GETVARARGS and CONCAT.

Rules:
- A block starts at pc 0, at every branch target, and after every branch or `RETURN`.
- Branching ops: all `JUMP*`, `FORNPREP`, `FORNLOOP`, `FORGPREP*`, `FORGLOOP`, `LOADB` when C≠0 (it skips C instructions), `JUMPX`.
- `FASTCALL*` and `FASTPCALL` do not branch. Their skip target does not start a block, because the fallback path already holds the real call.
- Dominators use the iterative Cooper-Harvey-Kennedy algorithm. Post-dominators use the same algorithm on the reversed graph, with a virtual exit node `-1` joined to every `RETURN` block. `ipdom` is `None` when the post-dominator is the virtual exit.
- Liveness is the standard backward dataflow over `regs_read` and `regs_written`.

- [ ] **Step 1: Write the failing tests.**
  - `test_if_else_diamond`: `if x then a() else b() end c()` gives 4 blocks. The join block's `idom` is the entry, and the entry's `ipdom` is the join.
  - `test_while_backedge`: `while x do a() end` has an edge to a block that dominates its source.
  - `test_fastcall_not_split`: `print(math.abs(x))` at `-O2` has no block boundary at the `FASTCALL1` skip target.
  - `test_liveness`: `local a = f() if g() then print(a) end` has a's register in `live_out` of the entry block.
- [ ] **Step 2: Run them and check that they fail.**
- [ ] **Step 3: Implement `cfg.py`.**
- [ ] **Step 4: Run them and check that they pass.**
- [ ] **Step 5: Commit** with `feat(decompiler): control-flow graph, dominators, liveness`.

---

### Task 4: AST nodes and printer

**Files:**
- Create: `Tools/Decompiler/nodes.py`
- Create: `Tools/Decompiler/emit.py`
- Test: `Tools/Decompiler/emit_test.py`

**Interfaces:**
- Produces in `nodes.py`, as dataclasses:
  - Expressions: `Nil`, `Bool(v)`, `Number(v: float)`, `String(v: bytes)`, `Vararg`, `Name(id: str)`, `Global(id: str)`, `Index(obj, key)`, `Call(fn, args: list, method: str | None = None)`, `Function(params: list[str], vararg: bool, body: list, name: str | None = None)`, `Table(array: list, hash: list[tuple])`, `BinOp(op: str, l, r)`, `UnOp(op: str, x)`, `IfExpr(cond, a, b)`.
  - Statements: `Local(names: list[str], values: list)`, `Assign(targets: list, values: list)`, `CallStmt(call: Call)`, `Return(values: list)`, `If(cond, then: list, orelse: list)`, `While(cond, body)`, `Repeat(body, cond)`, `NumFor(var, start, stop, step, body)`, `GenFor(vars: list[str], iters: list, body)`, `Break`, `Continue`, `Label(name)`, `Goto(name)`, `Comment(text)`, `LocalFunction(name, fn: Function)`.
- Produces in `emit.py`: `emit_block(stmts: list, indent: int = 0) -> str` and `emit_expr(e) -> str`.

Rules:
- Precedence, from low to high: `or` < `and` < comparisons (`< > <= >= ~= ==`) < `..` (right-associative) < `+ -` < `* / // %` < unary (`not # -`) < `^` (right-associative). Add parentheses only where they are needed.
- Strings: use `"` quotes. Escape `\\ \" \n \r \t`. Write other bytes below 0x20, 0x7F, and all bytes ≥ 0x80 as `\ddd` (3 digits).
- Keys and fields: use `.name` or `name =` only when the key matches `[A-Za-z_][A-Za-z0-9_]*` and is not a Luau keyword (`and break do else elseif end false for function if in local nil not or repeat return then true until while continue`). Otherwise use `["..."]`.
- Numbers: write integral values below 2^53 as integers. Otherwise use `repr()`. `inf` becomes `math.huge`, `-inf` becomes `-math.huge`, and `nan` becomes `0/0`.
- An `If` whose `orelse` holds exactly one `If` is written as `elseif`.
- `Goto` is written as the comment `-- goto <name>`. `Label` is written as the comment `-- ::<name>::`. Luau has no goto, so this marks the fallback region.
- Indent with a tab, to match `saveinstance.luau`.

- [ ] **Step 1: Write the failing tests.**
  - `test_precedence`: `BinOp("*", BinOp("+", a, b), c)` gives `(a + b) * c`. `BinOp("..", a, BinOp("..", b, c))` gives `a .. b .. c`.
  - `test_string_escapes`: `String(b'a"\n\x00\xff')` gives `"a\"\n\000\255"`. The text also compiles with `luau-compile`, and running `print(#<expr>)` with `luau` prints `6`.
  - `test_keyword_keys`: `Index(Name("t"), String(b"end"))` gives `t["end"]`, and `Index(Name("t"), String(b"x"))` gives `t.x`.
  - `test_elseif`: a nested `If` in `orelse` gives `elseif`.
  - `test_numbers`: `Number(3.0)` gives `3`, and `Number(float("inf"))` gives `math.huge`.
- [ ] **Step 2: Run them and check that they fail.**
- [ ] **Step 3: Implement `nodes.py` and `emit.py`.**
- [ ] **Step 4: Run them and check that they pass.**
- [ ] **Step 5: Commit** with `feat(decompiler): AST nodes and Luau printer`.

---

### Task 5: Straight-line lifting and fixture harness

**Files:**
- Create: `Tools/Decompiler/lift.py`
- Create: `Tools/Decompiler/decompile.py`
- Create: `Tools/Decompiler/fixtures/` (`.luau` files whose behavior shows up only through `print`)
- Test: `Tools/Decompiler/fixtures_test.py`

**Interfaces:**
- Consumes: `cfg.CFG`, `cfg.regs_read`, `nodes.*`, `emit.emit_block`.
- Produces in `lift.py`:
  - `class Namer`. It runs once per module and hands out unique names. `local(reg, pc) -> str` returns the debug locvar name when one covers (reg, pc), and otherwise `v<N>`. `param(i) -> str` returns `a<i+1>` when there is no debug info. `upval(i) -> str`.
  - `lift_block(ctx: FnCtx, block: Block) -> tuple[list, object | None]`. It returns the block's statements and its terminator: a condition expression for a conditional branch, or `None`.
  - `FnCtx(module, proto, cfg, namer, upnames: list[str])`.
- Produces in `decompile.py`:
  - `decompile_proto(m: Module, p: Proto, namer: Namer, upnames: list[str]) -> nodes.Function`.
  - `decompile_module(m: Module) -> tuple[str, Stats]`.
  - `Stats(functions: int, structured: int, fallback: int, failed: int, unknown_ops: Counter)`.
- In this task `decompile_proto` handles only functions with a single block. Task 6 replaces its body with the structurer.

Lifting rules (SPEC "Lifting rules"):
- Each register has a pending expression. A use takes the pending expression in place only when four conditions hold: the register is read exactly once inside the block, it is not in `live_out`, it is not a named local, and no instruction with side effects (a call, a store, `SETGLOBAL`, `SETUPVAL`) runs between the definition and the use. Otherwise, the definition becomes `local vN = expr`, or `Assign` if vN is already declared.
- `NAMECALL` A B aux, then `CALL`: this becomes `Call(obj, args, method=<aux string>)`.
- `CALL` with B=0 takes arguments up to the last multi-value expression. `CALL` with C=0 marks the result as multi-value for the next B=0 consumer.
- `NEWCLOSURE` and `DUPCLOSURE` recurse through `decompile_proto`. The child's `upnames` come from the `CAPTURE` instructions that follow: `VAL` or `REF` take the name of the register, and `UPVAL` takes the name of the parent's upvalue. When the closure lands in a local that is captured by its own `CAPTURE REF`, write `LocalFunction(name, fn)`.
- `NEWTABLE` or `DUPTABLE` followed by `SETTABLEKS`, `SETTABLE` or `SETTABLEN` on the same register, with constant keys, plus `SETLIST`, fold into a single `Table` node.
- The `local` declaration for debug-info locals is placed at the locvar's `startpc`. A `v<N>` local is declared where it is first written.
- `MOVE` into a named local is an `Assign`. For multiple assignment, when a run of `MOVE` instructions reads a register that an earlier `MOVE` in the same run wrote, first save the old value to a fresh `local vN` (Review Focus 4).

- [ ] **Step 1: Write the fixtures and the harness.** Fixtures: `calls.luau` (globals, imports, a method call, a call with multiple returns), `tables.luau` (array, hash, mixed, nested), `closures.luau` (a closure capturing a local and an upvalue, a recursive local function), `swap.luau` (`a, b = b, a`, `a, b, c = c, a, b`), `strings.luau` (escapes, `..` chains), `varargs.luau` (`...`, `select("#", ...)`, `{...}`). In `fixtures_test.py`, `test_fixtures` runs every `fixtures/*.luau` with each `(O, g)` in `[(1, 1), (2, 0)]` and checks three things:
  1. `decompile_module(read_module(compile_luau(src, O, g)))` gives text that `luau-compile` accepts.
  2. Running that text with `luau` gives the same stdout as running the original.
  3. `stats.fallback == 0` and `stats.failed == 0`.

  Use `subTest(fixture, O=O, g=g)`.
- [ ] **Step 2: Run them and check that they fail.**
- [ ] **Step 3: Implement `lift.py` and `decompile.py`** for single-block functions.
- [ ] **Step 4: Run them and check that they pass.**
- [ ] **Step 5: Commit** with `feat(decompiler): straight-line lifting with fixture harness`.

---

### Task 6: Conditions and if/elseif/else

**Files:**
- Create: `Tools/Decompiler/structure.py`
- Modify: `Tools/Decompiler/decompile.py` (`decompile_proto` builds the CFG, lifts every block and calls `structure_function`)
- Add fixtures: `ifs.luau`, `logic.luau`, `branch_assign.luau`

**Interfaces:**
- Consumes: `lift.lift_block`, `cfg.CFG`, `cfg.dominates`.
- Produces: `structure_function(ctx: FnCtx, lifted: dict[int, tuple[list, object]]) -> tuple[list, bool]`. It returns the body, and `True` if any fallback was used.

Algorithm:
- Walk the blocks recursively from the entry. At a conditional block B, take `join = ipdom[B]`, then structure the `then` region (the taken or not-taken successor, up to `join`) and the `else` region the same way. Turn the branch condition into `nodes.If`.
- Before structuring, merge short-circuit chains. When block X ends in a condition and one successor Y contains only a condition, and Y's other target equals one of X's targets, fold X and Y into a `BinOp("and"/"or", ...)`, using `UnOp("not")` where a branch is inverted. Repeat until nothing changes.
- Value chains: when several predecessors of a join write the same register and the register is live-in at the join (`x = a and b or c`), and every arm is a single expression, emit `local v = a and b or c`. When an arm is unsafe (for example a falsy constant in the middle position), use `IfExpr`.
- Declaring across branches: a `v<N>` register that is written in more than one region and read at or after the join gets `Local([name], [])` placed right before the `If` (Review Focus 3).
- Keep recursion depth independent of the size of the input. Build `elseif` chains with a loop, not with recursion.

- [ ] **Step 1: Add the fixtures.** `ifs.luau` (if, if/else, if/elseif/else, nested if), `logic.luau` (`a and b`, `a or b`, `not a`, `(a and b) or c` as a value and as a condition, `x == nil`, comparisons of every kind), `branch_assign.luau` (`local x; if c then x = 1 else x = 2 end print(x)`).
- [ ] **Step 2: Run `fixtures_test` and check that the new fixtures fail.**
- [ ] **Step 3: Implement `structure.py`** for non-loop control flow, and route `decompile_proto` through it.
- [ ] **Step 4: Run `fixtures_test` and check that it passes.**
- [ ] **Step 5: Commit** with `feat(decompiler): if/elseif/else and short-circuit recovery`.

---

### Task 7: Loops, break and continue

**Files:**
- Modify: `Tools/Decompiler/structure.py`
- Add fixtures: `loops.luau`

**Interfaces:**
- Consumes and produces the same as Task 6. Only `structure_function`'s internal behavior grows.

Algorithm:
- A loop header is a block H with a predecessor P where `dominates(H, P)`. The loop body is every block that can reach P without passing through H.
- `FORNPREP` followed by a body ending in `FORNLOOP` becomes `NumFor`. The loop variable is register A+2, so take its name from the locvar.
- `FORGPREP*` with `FORGLOOP` becomes `GenFor`. The vars are A+3 up to A+2+(aux & 0xFF), and the iterators are the values pending in A to A+2. `FORGPREP_INEXT` and `FORGPREP_NEXT` print as the plain `ipairs(t)` and `pairs(t)` calls that were lifted.
- For any other loop: when H ends in a condition that exits the loop, use `While(cond, body)`. When the back-edge block P ends in the condition, use `Repeat(body, cond)`. Otherwise use `While(Bool(True), body)`.
- Inside a loop body, a jump to the loop's exit block becomes `Break`. A jump to the continue target (the loop latch for `repeat` and `for`, or H for `while`) that is not the natural fallthrough becomes `Continue`.

- [ ] **Step 1: Add the fixture.** `loops.luau`: a numeric for with and without a step, a negative step, `pairs`, `ipairs`, a custom iterator, `while`, `repeat` with an `until` that reads a body local, `break` inside nested ifs, `continue`, loops nested 3 deep, and a loop that holds a closure capturing the loop variable.
- [ ] **Step 2: Run it and check that it fails.**
- [ ] **Step 3: Implement the loop structuring.**
- [ ] **Step 4: Run it and check that it passes.** Also run the whole suite.
- [ ] **Step 5: Commit** with `feat(decompiler): loop, break and continue recovery`.

---

### Task 8: Goto fallback, proto-level containment and deep nesting

**Files:**
- Modify: `Tools/Decompiler/structure.py`, `Tools/Decompiler/decompile.py`
- Modify: `Tools/Decompiler/fixtures_test.py`

**Interfaces:**
- Consumes: everything above.
- Produces: `decompile_module` never raises when it gets a `Module`. `Stats` counts are filled in.

Rules:
- When a region cannot be matched by the rules in Tasks 6 and 7, write its blocks in pc order. Each block gets a `Label("L<pc>")`, and its branches become `If(cond, [Goto(...)], [])` or `Goto`. Set the fallback flag to `True`.
- `decompile_proto` wraps the whole pipeline for one proto in `try`/`except Exception`. On failure, or when `Proto.error` is set, it emits `Comment("decompile failed: <reason>")` followed by `disasm.disasm_proto` inside a `--[[ ]]` block, and increments `stats.failed`. The closure that references the proto becomes `Function(params, vararg, [that comment])`, so the parent still prints.
- An unknown opcode raises inside lifting, which leads to the failure path above, and gets counted in `stats.unknown_ops[op]`.
- Recursion: every recursive walk either uses an explicit stack or is bounded by the nesting depth of the source. Call `sys.setrecursionlimit(10000)` in `decompile.py`. `# ponytail: raised limit, convert emit to explicit stack if corpus hits it`.

- [ ] **Step 1: Write the failing tests.**
  - `test_deep_nesting`: generate a source file with an `if/elseif` chain of 300 branches, and closures nested 50 deep. It decompiles and round-trips through `luau` with the same output.
  - `test_failed_proto_contained`: take a corrupted module from the reader test helper. The output contains `decompile failed:`, the main body still prints, and `stats.failed == 1`.
  - `test_irreducible_fallback`: hand-build a `Proto` whose code has two entries into a loop. The output contains `-- goto L`, and `stats.fallback == 1`.
- [ ] **Step 2: Run them and check that they fail.**
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run them and check that they pass.** Also run the whole suite.
- [ ] **Step 5: Commit** with `feat(decompiler): goto fallback and failure containment`.

---

### Task 9: CLI

**Files:**
- Create: `Tools/Decompiler/cli.py`
- Test: `Tools/Decompiler/cli_test.py`

**Interfaces:**
- Consumes: `reader.read_module`, `decompile.decompile_module`, `disasm.disasm_module`.
- Produces: `main(argv: list[str] | None = None) -> int` and `iter_inputs(path: Path) -> Iterator[tuple[str, bytes]]`. The latter yields (output stem, bytecode).

Rules:
- Input detection:
  - A directory: every `*.luauc` in it, sorted.
  - A file whose text contains `==== request`: every `"script":"<b64>"` value, with duplicates removed by sha1, each with the stem `blob_<sha1[:8]>`.
  - A file whose first byte is between 3 and 14: raw bytecode.
  - Anything else is treated as base64 text.
- `--only <glob>` filters stems with `fnmatch`.
- `--disasm` writes `X.disasm.txt` in addition to `X.luau`.
- The output header is 3 lines: `-- source: <name>`, `-- luau bytecode v<version>, <n> functions`, `-- decompiled by Tools/Decompiler`.
- A file-level `FormatError` writes `X.luau` with just the header and `-- failed: <reason>`, and counts as failed.
- The summary uses exactly the SPEC format. It goes to stdout and to `<outdir>/_summary.txt`:

```
files <n>  ok <n>  partial <n>  failed <n>
functions <n>  structured <n>  goto-fallback <n>
unknown opcodes: {<op>: <count>, ...}   unknown constant tags: {...}
```

- The exit code is 0 unless the input does not exist.

- [ ] **Step 1: Write the failing tests.**
  - `test_folder_input`: create a temporary directory with 2 compiled fixtures and 1 file of garbage bytes. `main([dir, "-o", out])` writes 3 `.luau` files, and the summary line starts with `files 3  ok 2  partial 0  failed 1`.
  - `test_request_log`: a temporary log with the same base64 body 3 times gives exactly 1 `blob_*.luau`.
  - `test_only_and_disasm`: `--only "*calls*" --disasm` writes only the calls fixture, as both `.luau` and `.disasm.txt`.
- [ ] **Step 2: Run them and check that they fail.**
- [ ] **Step 3: Implement `cli.py`** with `argparse`.
- [ ] **Step 4: Run them and check that they pass.**
- [ ] **Step 5: Commit** with `feat(decompiler): command-line interface`.

---

### Task 10: Corpus run and tuning

**Files:**
- Modify: whichever of `lift.py`, `structure.py` and `emit.py` the corpus shows to be wrong. Add one fixture for each bug that gets fixed.
- Create: `Tools/Decompiler/README.md`. It holds usage, the test command and how to fetch the `bin/` tools (download `luau-windows.zip` from the latest `luau-lang/luau` release into `Tools/Decompiler/bin/`).

- [ ] **Step 1: Run the corpus.** Run `python Tools/Decompiler/cli.py BytecodeDump -o BytecodeDump_decompiled`. Record the summary.
- [ ] **Step 2: Parse-check the outputs.** Run `luau-compile --null` on every output. Count the files it rejects.
- [ ] **Step 3: Fix the issues in order.** Work through file failures, then unknown opcodes, then outputs that do not compile, then goto fallbacks, starting with the largest count. For each pattern, reproduce it as a minimal fixture, fix it, and run the suite again. Commit each fix as `fix(decompiler): <pattern>`.
- [ ] **Step 4: Check the targets.** The targets are `failed 0`, fallback below 0.5% of functions, and 0 outputs rejected by `luau-compile`. Hand-read 20 random outputs (`random.seed(0)`) and note anything that is hard to read in the final report.
- [ ] **Step 5: Write the README and commit** with `docs(decompiler): usage and test instructions`.
