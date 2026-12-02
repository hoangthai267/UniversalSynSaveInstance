"""Rojo-style output layout: one file per script at its place in the instance tree.

The dump writes `_manifest.jsonl` next to the .luauc files, one JSON object per script:
    {"file": "0001_x.luauc", "path": ["ReplicatedStorage", "Shared", "Util"], "class": "ModuleScript"}
"""
import json
import re
from pathlib import Path

MANIFEST = "_manifest.jsonl"
SUFFIX = {"LocalScript": ".client", "Script": ".server"}
_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{k}" for k in range(1, 10)), *(f"LPT{k}" for k in range(1, 10))}


def safe(name: str) -> str:
    """An instance name made valid as a Windows file or folder name."""
    s = _BAD.sub("_", name).rstrip(" .") or "_"
    if s.split(".")[0].upper() in _RESERVED:
        s = "_" + s
    return s


def read_manifest(folder: Path) -> list | None:
    """[(file name, path segments, class name)] in dump order, or None when the folder has no manifest."""
    f = folder / MANIFEST
    if not f.exists():
        return None
    out = []
    for line in f.read_text(encoding="utf-8").splitlines():
        if line.strip():
            e = json.loads(line)
            out.append((e["file"], list(e["path"]), e["class"]))
    return out


def plan(entries: list) -> dict:
    """file name -> relative output path (posix) for every manifest entry."""
    is_script_path = {tuple(p) for _, p, _ in entries}
    has_children = {tuple(p[:k]) for _, p, _ in entries for k in range(1, len(p))} & is_script_path
    dirs = {(): ""}  # instance path prefix -> output folder
    used = {}  # output folder -> names taken (casefolded)

    def take(folder: str, name: str) -> str:
        taken = used.setdefault(folder, set())
        base, k, cand = name, 1, name
        while cand.casefold() in taken:
            k += 1
            cand = f"{base} ({k})"
        taken.add(cand.casefold())
        return cand

    def folder_of(prefix: tuple) -> str:
        if prefix not in dirs:
            parent = folder_of(prefix[:-1])
            seg = safe(prefix[-1])
            # folders with the same name merge; only scripts get " (2)"
            used.setdefault(parent, set()).add(seg.casefold())
            dirs[prefix] = f"{parent}/{seg}" if parent else seg
        return dirs[prefix]

    out, first_at = {}, {}
    for file, path, cls in entries:
        key = tuple(path)
        parent = folder_of(key[:-1])
        suffix = SUFFIX.get(cls, "")
        if key in has_children and key not in first_at:
            first_at[key] = file
            folder = folder_of(key)
            out[file] = f"{folder}/init{suffix}.luau"
            continue
        name = take(parent, safe(path[-1]))
        out[file] = f"{parent}/{name}{suffix}.luau" if parent else f"{name}{suffix}.luau"
    return out


SERVICES = {"Workspace", "ReplicatedStorage", "ReplicatedFirst", "StarterPlayer", "StarterGui", "StarterPack",
            "Players", "Lighting", "SoundService", "Teams", "TestService", "Chat", "TextChatService",
            "ServerScriptService", "ServerStorage", "LocalizationService", "MaterialService"}


def project(name: str, entries: list) -> dict:
    """A minimal default.project.json mapping each top-level service to its folder.

    Roots that are not services (a character or other instance outside the DataModel tree) keep their folder
    but are left out of the project, since Rojo cannot place them."""
    tree = {"$className": "DataModel"}
    for _, path, _ in entries:
        svc = path[0]
        if svc in SERVICES:
            tree.setdefault(svc, {"$className": svc, "$path": safe(svc)})
    return {"name": name, "tree": tree}
