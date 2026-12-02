"""Test helpers shared by the *_test.py files."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
BIN = HERE / "bin"
CORPUS = HERE.parent.parent / "BytecodeDump"
EXE = ".exe" if os.name == "nt" else ""


def tool(name: str) -> Path:
    path = BIN / (name + EXE)
    if not path.exists():
        raise unittest.SkipTest(f"{path} missing (see Tools/Decompiler/README.md)")
    return path


def _run(args: list, src: str) -> subprocess.CompletedProcess:
    fd, name = tempfile.mkstemp(suffix=".luau")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            f.write(src)
        try:
            return subprocess.run(args + [name], capture_output=True, timeout=20)
        except subprocess.TimeoutExpired:
            return subprocess.CompletedProcess(args, 124, b"", b"timed out after 20s")
    finally:
        os.unlink(name)


def compile_luau(src: str, O: int = 1, g: int = 1) -> bytes:
    r = _run([str(tool("luau-compile")), "--binary", f"-O{O}", f"-g{g}"], src)
    if r.returncode != 0:
        raise AssertionError("luau-compile failed: " + r.stderr.decode(errors="replace") + r.stdout.decode(errors="replace"))
    return r.stdout


def compile_text(src: str, O: int = 1, g: int = 1) -> str:
    r = _run([str(tool("luau-compile")), "--text", f"-O{O}", f"-g{g}"], src)
    if r.returncode != 0:
        raise AssertionError("luau-compile failed: " + r.stdout.decode(errors="replace"))
    return r.stdout.decode("utf-8", errors="replace")


def check_compiles(src: str) -> str | None:
    """Return None if luau-compile accepts src, else its error text."""
    r = _run([str(tool("luau-compile")), "--null"], src)
    return None if r.returncode == 0 else (r.stdout + r.stderr).decode(errors="replace")


def run_luau(src: str) -> str:
    r = _run([str(tool("luau"))], src)
    return (r.stdout + r.stderr).decode("utf-8", errors="replace").replace("\r\n", "\n")


def encode_ops(raw: bytes) -> bytes:
    """Re-encode every opcode byte of raw luau-compile output with Roblox's (op*227)&0xFF."""
    import reader
    m = reader.read_module(raw, encoded=False)
    out = bytearray(raw)
    for p in m.protos:
        for i in p.code:
            off = p.code_offset + 4 * i.pc
            out[off] = (out[off] * 227) & 0xFF
    return bytes(out)


def corrupt_module(raw: bytes) -> bytes:
    """Set proto 0's constant-count varint to 0x7F so that proto fails to parse."""
    import reader
    m = reader.read_module(raw, encoded=False)
    p = m.protos[0]
    out = bytearray(raw)
    out[p.code_offset + 4 * p.sizecode] = 0x7F
    return bytes(out)
