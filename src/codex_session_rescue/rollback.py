"""Restore old prefixes, retaining newer lines, compression choices and child segments."""

from __future__ import annotations

import shutil
import uuid
from pathlib import Path

from .discovery import key_for, segments
from .indexes import Restore
from .segments import Layout, Paths, decode, encode, rewrite
from .storage import Json, checksum, need, pack, parse
from .vault import verified

type Originals = dict[str, tuple[Path, str]]


def check_prefixes(paths: Paths, thread: str, plan: Json) -> dict[str, str]:
    by_key = {key_for(n, thread): n for n in paths}
    result = {}
    for name, info in plan["post"].items():
        key = key_for(name, thread)
        need(key in by_key, "A previous segment is missing.")
        current = by_key[key]
        need(
            checksum(paths[current], info["length"]) == info["logical"],
            "A saved segment prefix changed. Refusing to overwrite later edits.",
        )
        result[name] = current
    return result


def undo(
    paths: Paths,
    layouts: list[Layout],
    tmp: Path,
    vault: Path,
    home: Path,
    thread: str,
    chosen: list[Json],
) -> tuple[Paths, list[Layout], Restore, Originals]:
    cache: Restore = {}
    physical: Originals = {}
    keep = set(paths.values())
    for ref in reversed(chosen):
        base, meta, plan = verified(vault, home, thread, ref)
        need(plan["action"] == "clean", "Invalid cleanup stack.")
        names = check_prefixes(paths, thread, plan)
        dispose = {p for p in paths.values() if p.parent == tmp and p not in keep}
        current = dict(paths)
        for oldname in segments(meta["files"]):
            name = names[oldname]
            info = plan["post"][oldname]
            if not info["changed"]:
                continue
            size = info["length"]
            raw = base / "raw" / oldname
            original = decode(raw, tmp)
            if original.parent == tmp:
                dispose.add(original)
            p = paths[name]
            if p.stat().st_size == size:
                current[name] = original
                physical[name] = (raw, checksum(original))
            else:
                merged = tmp / uuid.uuid4().hex
                with merged.open("xb") as out, original.open("rb") as old, p.open("rb") as new:
                    shutil.copyfileobj(old, out, 2**22)
                    new.seek(size)
                    shutil.copyfileobj(new, out, 2**22)
                current[name] = merged
                dispose.add(merged)
        for key, table, item, prior, after in plan["changes"]:
            if table != "thread_items":
                continue
            pair = (key, *item)
            if pair in cache:
                need(
                    pack(parse(cache[pair][1])) == pack(parse(after[0])),
                    "Discontinuous item changes.",
                )
                cache[pair] = (cache[pair][0], prior[0])
            else:
                cache[pair] = (after[0], prior[0])
        paths, layouts, _ = rewrite(current, layouts, tmp, thread, None)
        for file in dispose:
            need(file.parent == tmp and file not in keep, "Unexpected scratch file.")
            file.unlink()
    return paths, layouts, cache, physical


def targets(
    raw: Path, before: Paths, after: Paths, tmp: Path, originals: Originals
) -> tuple[Paths, Json]:
    sources = {}
    post = {}
    for name, p in after.items():
        logical = checksum(p)
        changed = checksum(before[name]) != logical
        src = raw / name
        original = originals.get(name)
        if not changed:
            dest = src
        elif original and original[1] == logical and original[0].suffix == src.suffix:
            dest = original[0]
        else:
            dest = encode(p, tmp) if name.endswith(".zst") else p
        sources[name] = dest
        post[name] = {
            "size": dest.stat().st_size,
            "hash": checksum(dest),
            "length": p.stat().st_size,
            "logical": logical,
            "changed": changed,
        }
    return sources, post
