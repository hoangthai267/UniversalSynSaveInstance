# Luau Bytecode Decompiler: Design Spec

Date: 2026-12-02. Status: approved in chat and waiting for review of this written version.

## Goal

This is an offline tool. It turns Roblox Luau bytecode dumps into readable Luau source. It replaces the remote `api.lua.expert/decompile` service for scripts that are already dumped.

- **Phase A (this spec):** produce readable source. Rebuild `if`, loops and expressions, and use real local names when the bytecode has debug info. The output does not have to recompile to identical bytecode.
- **Phase B (later, not in this spec):** make the output recompile to equivalent behavior. Only the AST and printer layers change for Phase B.

## Inputs and corpus

- `BytecodeDump/*.luauc` contains 2396 unique client scripts from one game. They were dumped with an in-executor `getscriptbytecode` loop, and each file is named after the script's full path. This folder and the request log are gitignored because they are game data.
- `decompile_requests.txt` is a log of POST bodies (`{"script": "<base64>"}`). Today all 1296 entries hold the same blob, so this file is only a secondary input.
- Single `.luauc` files, raw or base64.

## Bytecode format facts (checked against the corpus)

- Header: `version = 14`, `typesversion = 3`. This is the current Luau `LBC_VERSION_MAX`. It is not a fork.
- The opcode byte uses Roblox encoding: `stored = (op * 227) & 0xFF`, and `op = (stored * 203) & 0xFF`. Plain `luau-compile` output is not encoded, so the reader takes an `encoded` flag. The CLI detects the encoding automatically.
- Layout: string table (varint count, then a varint length and bytes for each string), userdata type remap (pairs of `u8 index` and `varint string`, ended by a 0 byte), varint proto count, the protos, varint main proto id, and an optional 24-byte trailer.
- Since v12, each proto starts with a varint byte size. With size prefixes only, 2396 of 2396 files frame exactly. 2285 files end in a 24-byte trailer that looks random (probably a hash or signature). The reader ignores the trailer.
- Opcodes run from 0 to 94, and constant tags from 0 to 11, as in `Common/include/Luau/Bytecode.h` on Luau master. The proto field widths that changed in v12 to v14 (the cost field, constant tags 9, 10 and 11) are fitted to the corpus and to `luau-compile` 0.748 output. The rule is that each proto must use exactly its size prefix.

## Architecture

Folder: `Tools/Decompiler/`. Python 3.13 with the standard library only. There is one module per stage, and data flows in one direction.

| Module | Responsibility | Output |
|---|---|---|
| `reader.py` | Frames the file with the size prefixes. Parses the string table, the userdata remap, each proto (header, type info, code, constants, children, line info, debug info) and the trailer. | `Module`, `Proto` |
| `opcodes.py` | The opcode table: name, operand format (ABC, AD or E) and whether an AUX word follows. Decodes Roblox encoding. | decoded `Insn` list |
| `disasm.py` | Prints readable disassembly with constants, imports and names filled in. This is the `--disasm` mode. | text |
| `cfg.py` | Splits code into basic blocks and builds the CFG. Computes dominators and post-dominators. | `CFG` |
| `lift.py` | Turns register operations into expression and statement IR, and inlines temporary registers. | IR |
| `structure.py` | Rebuilds loops, if/elseif/else, break/continue and short-circuit logic. Uses labelled `goto` blocks as the fallback. | AST |
| `nodes.py` | Defines the AST node dataclasses. It is not named `ast.py`, so it does not shadow the stdlib module. | node types |
| `emit.py` | Prints the AST as Luau, with correct precedence, string escaping and local names. | `.luau` text |
| `decompile.py` | Runs reader output through cfg, lift, structure and emit for each proto, keeps failures inside one proto, and counts stats. | text and `Stats` |
| `cli.py` | Reads the input, runs the pipeline for each file, writes the output and the summary. | files |

Pipeline: bytes, then `Module`, then for each proto `Insn[]`, then `CFG`, then IR, then AST, then text.

## Lifting rules (`lift.py`)

- Each register holds an expression that is not yet written out. A temporary is inlined only if it is read exactly once, nothing with side effects runs between its definition and its use, and it is not a named local. Any other value is written as `local vN = expr`.
- Local names come from the debug info (name, register and pc range). With no debug info, a register that stays live after its first use becomes `vN`.
- `CALL` with B=0 or C=0 links to the variadic expression before or after it (multiple returns and `...`).
- `NEWCLOSURE` or `DUPCLOSURE` followed by `CAPTURE` instructions becomes a nested function. The body is decompiled recursively, and the upvalue names come from the parent.
- `NEWTABLE` or `DUPTABLE` followed by `SETTABLEKS` or `SETLIST` on the same register becomes one table constructor.
- `FASTCALL*` and `FASTPCALL` are dropped, because the `CALL` that follows them holds the real call.

## Structuring rules (`structure.py`), applied in this order

1. **Loops.** A back edge to a block that dominates it marks a loop. `FORNPREP` with `FORNLOOP` becomes a numeric `for`. `FORGPREP*` with `FORGLOOP` becomes a generic `for`. Any other loop becomes `while` (test at the top) or `repeat ... until` (test at the bottom). A jump to the loop exit is `break`. A jump to the continue target is `continue`.
2. **Short-circuit logic.** A chain of conditional jumps to the same pair of targets becomes `and`, `or` or `not`. If the chain produces a value (blocks that write the same register), it becomes an `and`/`or` expression, or an if-expression when the `and`/`or` form would be unsafe.
3. **If statements.** The merge point is the immediate post-dominator of the branch. A nested else-if becomes `elseif`.
4. **Fallback.** A region that is not reducible is written as `::Lnn::` labels with comments that show the `goto`. Every function still gives readable output.

## Output and CLI

```
python Tools/Decompiler/cli.py <input> [-o <outdir>] [--disasm] [--only <glob>]
```

- `<input>` can be a folder of `.luauc` files, one `.luauc` file, a base64 file, or the request log. Duplicate blobs in the log are removed.
- The default output folder is `<input>_decompiled/`. This folder pattern is gitignored.
- `X.luauc` is written as `X.luau`. A blob from the log is written as `blob_<sha1-8>.luau`. `--disasm` writes `X.disasm.txt`.
- Every output file starts with a short header comment: source file, version and proto count.
- The summary is printed and also written to `<outdir>/_summary.txt`. It counts files (ok, partial, failed), functions (structured, goto-fallback), unknown opcodes and unknown constant tags.

## Error handling

- **File level:** if the header or string table is bad, the file counts as `failed` and the run continues.
- **Proto level:** an exception in a proto is replaced by a `--[[ decompile failed: <reason> ]]` block that holds the proto's disassembly. The file counts as `partial`. The size prefixes stop one bad proto from shifting the protos after it.
- **Unknown opcode or constant tag:** it is printed as `<?op N?>` and counted in the summary. It never crashes the run.

## Testing

- The framework is stdlib `unittest`. Test files are named `*_test.py` because the repo `.gitignore` ignores `test*.*`. Run the tests with `python -m unittest discover -s Tools/Decompiler -p "*_test.py"`.
- Tool: the official `luau-compile`, `luau` and `luau-analyze` (release 0.748, v14 output) are in `Tools/Decompiler/bin/`. This folder is gitignored. The tools are for development only, and the decompiler does not need them at runtime.

1. **Reader test:** every corpus file parses. Each proto uses exactly its size prefix, and the trailer is 0 or 24 bytes. If the corpus is missing, this test is skipped.
2. **Disassembly test:** for each fixture, the decoded opcodes and operands match `luau-compile --text`.
3. **Construct fixtures:** small `.luau` snippets, one per construct (nested if/elseif, all loop kinds, break/continue, `a and b or c`, closures with upvalues, table constructors, method calls, varargs). They show their behavior only through `print`. While the tests run, each fixture is compiled with `luau-compile --binary` at `-O1 -g1` and at `-O2 -g0`. No compiled binaries are checked in.
4. **Round trip:** the decompiled output must compile with `luau-compile`. When it is run with `luau`, it must print the same output as the original fixture. The fixtures must not use the goto fallback. This behavior check replaces golden text files, because exact text is fragile and does not prove that the output is correct.
5. **Corpus smoke run:** a full run over `BytecodeDump/`. Targets: `failed 0`, goto fallback in less than 0.5% of functions, and 20 random outputs checked by hand for readability.

## Out of scope for Phase A

- Exact recompilation (Phase B).
- A Luau or in-executor port, or hooking the tool into `saveinstance.luau`.
- Type annotations from the type info. It is parsed but not printed.
- Experimental class opcodes 86 and 90 to 94. They are printed as `<?op N?>` if they appear.
