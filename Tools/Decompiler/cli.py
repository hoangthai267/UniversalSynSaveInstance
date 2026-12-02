"""Command line: decompile a folder of .luauc dumps, one bytecode file, a base64 file or a request log.

    python Tools/Decompiler/cli.py <input> [-o <outdir>] [--disasm] [--only <glob>]
"""
import argparse
import base64
import binascii
import fnmatch
import hashlib
import json
import re
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import disasm  # noqa: E402
import reader  # noqa: E402
import rojo  # noqa: E402
from decompile import decompile_module  # noqa: E402

_SCRIPT = re.compile(r'"script"\s*:\s*"([A-Za-z0-9+/=]*)"')


def iter_inputs(path: Path):
    """Yield (output stem, source name, bytecode)."""
    if path.is_dir():
        for f in sorted(path.glob("*.luauc")):
            yield f.stem, f.name, f.read_bytes()
        return
    data = path.read_bytes()
    if b"==== request" in data[:4096]:
        seen = set()
        for m in _SCRIPT.finditer(data.decode("utf-8", errors="replace")):
            blob = base64.b64decode(m.group(1))
            h = hashlib.sha1(blob).hexdigest()
            if h not in seen:
                seen.add(h)
                yield f"blob_{h[:8]}", f"{path.name}#{h[:8]}", blob
        return
    if data and data[0] <= 14:
        yield path.stem, path.name, data
        return
    try:
        yield path.stem, path.name, base64.b64decode(b"".join(data.split()), validate=True)
    except (binascii.Error, ValueError):
        yield path.stem, path.name, data  # not base64: let the reader report it


def main(argv: list | None = None) -> int:
    ap = argparse.ArgumentParser(description="Decompile Roblox Luau bytecode into readable source.")
    ap.add_argument("input", type=Path)
    ap.add_argument("-o", "--out", type=Path)
    ap.add_argument("--disasm", action="store_true", help="also write <name>.disasm.txt")
    ap.add_argument("--only", help="glob on output names, e.g. '*Controller*'")
    ap.add_argument("--layout", choices=["flat", "rojo"], default="flat",
                    help="rojo: write each script at its place in the instance tree (needs _manifest.jsonl)")
    args = ap.parse_args(argv)
    if not args.input.exists():
        print(f"input not found: {args.input}", file=sys.stderr)
        return 2
    places, instance, entries = {}, {}, []
    if args.layout == "rojo":
        entries = rojo.read_manifest(args.input) if args.input.is_dir() else None
        if entries is None:
            print(f"--layout rojo needs a dump folder with {rojo.MANIFEST} (re-dump with the current dump script)",
                  file=sys.stderr)
            return 2
        places = rojo.plan(entries)
        instance = {f: f"{'.'.join(path)} ({cls})" for f, path, cls in entries}
    out = args.out or args.input.with_name(args.input.stem + "_decompiled")
    out.mkdir(parents=True, exist_ok=True)

    def target(stem: str, name: str, ext: str = ".luau") -> Path:
        if args.layout == "flat":
            return out / f"{stem}{ext}"
        rel = places.get(name) or f"_unmapped/{stem}.luau"
        p = out / (rel[:-len(".luau")] + ext)
        p.parent.mkdir(parents=True, exist_ok=True)
        return p

    files = ok = partial = failed = 0
    funcs = structured = fallback = 0
    unknown_ops, unknown_tags = Counter(), Counter()
    for stem, name, data in iter_inputs(args.input):
        if args.only and not fnmatch.fnmatch(stem, args.only):
            continue
        files += 1
        head = f"-- source: {name}\n" + (f"-- instance: {instance[name]}\n" if name in instance else "")
        try:
            m = reader.read_module(data)
        except reader.FormatError as e:
            failed += 1
            target(stem, name).write_text(head + f"-- failed: {e}\n", encoding="utf-8")
            continue
        try:
            text, st = decompile_module(m)
        except Exception as e:  # noqa: BLE001 - one bad file never stops the run
            failed += 1
            target(stem, name).write_text(head + f"-- failed: {type(e).__name__}: {e}\n", encoding="utf-8")
            continue
        for p in m.protos:
            if p.error and "unknown constant tag" in p.error:
                unknown_tags[p.error.rsplit(" ", 1)[-1]] += 1
        head += f"-- luau bytecode v{m.version}, {len(m.protos)} functions\n-- decompiled by Tools/Decompiler\n"
        target(stem, name).write_text(head + "\n" + text, encoding="utf-8")
        if args.disasm:
            target(stem, name, ".disasm.txt").write_text(disasm.disasm_module(m), encoding="utf-8")
        funcs += st.functions
        structured += st.structured
        fallback += st.fallback
        unknown_ops.update(st.unknown_ops)
        if st.failed:
            partial += 1
        else:
            ok += 1

    summary = (f"files {files}  ok {ok}  partial {partial}  failed {failed}\n"
               f"functions {funcs}  structured {structured}  goto-fallback {fallback}\n"
               f"unknown opcodes: {json.dumps(dict(unknown_ops))}   "
               f"unknown constant tags: {json.dumps(dict(unknown_tags))}\n")
    (out / "_summary.txt").write_text(summary, encoding="utf-8")
    if args.layout == "rojo":
        proj = rojo.project(args.input.name, entries)
        (out / "default.project.json").write_text(json.dumps(proj, indent=2) + "\n", encoding="utf-8")
    print(summary, end="")
    print(f"output: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
