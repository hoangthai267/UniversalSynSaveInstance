# Luau Decompiler

This is an offline decompiler for Roblox Luau bytecode (versions 12 to 14). It reads Roblox's opcode encoding and plain `luau-compile` output. It turns bytecode dumps into Luau source you can read. It uses only the Python 3.13 standard library.

## Usage

```
python Tools/Decompiler/cli.py <input> [-o <outdir>] [--disasm] [--only <glob>]
```

`<input>` can be any of these:

- a folder of `*.luauc` files
- one `.luauc` file
- a file that contains base64 bytecode
- a `decompile_requests.txt` log. The tool collects each distinct `"script"` body once.

By default the output goes to `<input>_decompiled/`, with one `.luau` file per input. `--disasm` also writes `.disasm.txt` files. `--only "*Controller*"` limits the run to matching names. The tool prints a summary and also writes it to `_summary.txt`:

```
files 2396  ok 2395  partial 0  failed 1
functions 23785  structured 23722  goto-fallback 63
```

- `partial` means that at least one function in the file failed. That function holds a `--[[ decompile failed: ... ]]` comment with its disassembly.
- `failed` means the file could not be read. For example, a version-0 blob holds a compile error message and no code.
- `goto-fallback` counts functions with control flow the tool could not structure. Those functions show their blocks with `-- ::Lnn::` and `-- goto Lnn` comments, so they do not run as written.

### Rojo layout

`--layout rojo` writes each script at its place in the instance tree instead of one flat folder. It reads `_manifest.jsonl` from the dump folder. The dump script in the repo's main README writes that file. Each line of it describes one script:

```json
{"file": "0001_x.luauc", "path": ["ReplicatedStorage", "Shared", "Util"], "class": "ModuleScript"}
```

- `LocalScript` becomes `Name.client.luau`, `Script` becomes `Name.server.luau`, and `ModuleScript` becomes `Name.luau`.
- A script with child scripts becomes the folder `Name/` with `init.luau` (or `init.client.luau` / `init.server.luau`) inside.
- Other instances on the path (Folders, ScreenGuis and so on) become plain folders.
- Siblings with the same name get ` (2)`, ` (3)`, and so on. Characters Windows does not allow in file names become `_`.
- Each file's header records the full instance path and class (`-- instance: ReplicatedStorage.Shared.Util (ModuleScript)`).
- `default.project.json` maps each top-level service to its folder, so Rojo and luau-lsp can resolve `require` paths.
- A `.luauc` file that the manifest does not list goes to `_unmapped/`.

To dump bytecode from a game, run `getscriptbytecode` in an executor and write each script to `BytecodeDump/<n>_<FullName>.luauc`. `BytecodeDump/` and `*_decompiled/` are gitignored because they hold game code.

## Tests

```
python -m unittest discover -s Tools/Decompiler -p "*_test.py"
```

Most tests need the official Luau tools in `Tools/Decompiler/bin/`. Download `luau-windows.zip` from the latest release at https://github.com/luau-lang/luau/releases and unzip it into that folder, which is gitignored. Without the tools, those tests are skipped.

The main test is `fixtures_test.py`. Each file in `fixtures/` is compiled at `-O1 -g1` and at `-O2 -g0`. The test decompiles the result and checks three things: the output compiles, it prints the same output as the original when run with `luau`, and no function uses the goto fallback. Test files end in `_test.py` because the repo `.gitignore` ignores `test*.*`.

## Layout

| Module | Job |
|---|---|
| `reader.py` | Splits the file with the per-function size prefixes, then parses constants, code, line info and debug info |
| `opcodes.py` | Opcode table (0 to 94) and Roblox opcode decoding (`op * 203 & 0xFF`) |
| `disasm.py` | Readable disassembly |
| `cfg.py` | Basic blocks, dominators, post-dominators, liveness and register read/write sets |
| `lift.py` | Groups register values into webs, inlines temporaries, and builds expressions and statements for each block |
| `structure.py` | Rebuilds `if`/`elseif`, `and`/`or`, all loop kinds and `break`/`continue`, cleans the result, and falls back to gotos when needed |
| `emit.py` | Prints Luau: precedence, string escapes, `do return end` where needed |
| `decompile.py` | Runs the pipeline for each function. A failing function becomes a comment with its disassembly. |
| `cli.py` | Command line |

## Known limits

- Roblox dumps carry no local or upvalue names. Variables print as `v1`, `v2`, … and parameters as `a1`, `a2`, …. A closure stored in a local takes the function's debug name when it has one.
- An `or` chain that starts with a constant default (`x == "a" or x == "b" or x == "c"`) prints as nested `if` statements that assign a boolean local. The result is correct but long.
- The output does not reproduce the original bytecode exactly. That is phase B in `SPEC.md`.
