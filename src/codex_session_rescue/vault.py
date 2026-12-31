"""Verified snapshots and a single, home-bound stack journal in a private vault."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

from .discovery import DATABASE_FILES, HISTORY, STATE, discover, key_for, segments
from .storage import (
    DIGEST,
    ID,
    Json,
    checksum,
    copy_file,
    digest,
    need,
    pack,
    parse,
    reserve,
    safe,
    save,
)

RUN = r"batch-[a-f0-9]{20}"
FORMAT = 1


def ledger(vault: Path, home: Path) -> Json:
    path = safe(vault / "ledger.json")
    if not path.exists():
        need(
            not vault.exists() or not any(vault.iterdir()),
            "Missing ledger or nonempty vault. Use the original dedicated vault.",
        )
        return {"format": FORMAT, "home": str(home), "pending": None, "stacks": {}, "history": []}
    body = parse(safe(path, file=True).read_bytes())
    book = body["ledger"]
    need(
        digest(pack(book)) == body["sha256"]
        and book["format"] == FORMAT
        and book["home"] == str(home),
        "Damaged ledger or vault belongs to a different home.",
    )
    for thread, refs in book["stacks"].items():
        need(re.fullmatch(ID, thread) and isinstance(refs, list), "Invalid session stack.")
        for ref in refs:
            validate_ref(ref, thread)
    if book["pending"] is not None:
        validate_ref(book["pending"], book["pending"]["thread"])
    return book


def validate_ref(ref: Json, thread: str) -> None:
    need(
        re.fullmatch(ID, thread)
        and ref["thread"] == thread
        and re.fullmatch(RUN, ref["run"])
        and re.fullmatch(DIGEST, ref["sha256"]),
        "Invalid backup reference.",
    )


def update(vault: Path, home: Path, old: Json, new: Json) -> None:
    need(ledger(vault, home) == old, "Ledger changed during maintenance.")
    save(vault / "ledger.json", {"ledger": new, "sha256": digest(pack(new))})
    need(ledger(vault, home) == new, "Ledger read-back failed.")


def snapshot(home: Path, thread: str, tmp: Path, recovery: bool) -> Json:
    initial = discover(home, thread)
    for name, value in initial.items():
        if name.endswith("-journal") and value[0]:
            # SQLite may leave a cold journal after a pre-commit crash. Preserve
            # it in the snapshot. Never discard or truncate a live sidecar.
            with (home / name).open("rb") as journal:
                cold = journal.read(8) == bytes(8)
            need(
                cold or (recovery and name == HISTORY + "-journal"),
                "Unfinished SQLite transaction.",
            )
    reserve(tmp, sum(st[0] for st in initial.values()) * 2)
    files = {}
    for n, st in initial.items():
        dest = tmp / "raw" / n
        copy_file(home / n, dest)
        files[n] = {"size": st[0], "sha256": checksum(dest)}
    result = {
        "format": FORMAT,
        "thread": thread,
        "home": str(home),
        "initial": initial,
        "files": files,
    }
    unchanged(home, result)
    return result


def unchanged(home: Path, meta: Json) -> None:
    need(
        meta["initial"] == discover(home, meta["thread"]),
        "Source files changed. Make a fresh plan.",
    )
    for name, info in meta["files"].items():
        need(checksum(home / name) == info["sha256"], "Source content changed during maintenance.")


def verify_raw(root: Path, meta: Json, home: Path, thread: str) -> None:
    need(
        meta["format"] == FORMAT and meta["thread"] == thread and meta["home"] == str(home),
        "Snapshot belongs to a different target.",
    )
    files = meta["files"]
    need(
        {HISTORY, STATE} <= set(files) and segments(files) and set(files) == set(meta["initial"]),
        "Snapshot inventory incomplete.",
    )
    for n, info in files.items():
        if n not in DATABASE_FILES:
            key_for(n, thread)
        p = safe(root / "raw" / n, file=True)
        need(
            p.stat().st_size == info["size"] and checksum(p) == info["sha256"],
            "Snapshot checksum mismatch. Keep all copies.",
        )


def persist(tmp: Path, vault: Path, home: Path, meta: Json, plan: Json | None) -> Json:
    safe(vault).mkdir(mode=0o700, exist_ok=True)
    if not (vault / "ledger.json").exists():
        empty = ledger(vault, home)
        update(vault, home, empty, empty)
    run = safe(vault / (("batch-" if plan else "safety-") + uuid.uuid4().hex[:20]))
    run.mkdir(mode=0o700)
    for n in meta["files"]:
        copy_file(tmp / "raw" / n, run / "raw" / n)
    save(run / "manifest.json", meta)
    verify_raw(run, meta, home, meta["thread"])
    ref = {"thread": meta["thread"], "run": run.name, "sha256": digest(pack(meta))}
    if plan:
        need(plan["manifest"] == ref["sha256"], "Snapshot differs from the rehearsed plan.")
        save(run / "plan.json", plan)
        ref["sha256"] = digest(pack(plan))
        ref["saved_bytes"] = sum(
            meta["files"][n]["size"] - post["size"] for n, post in plan["post"].items()
        )
        ref["policy"] = plan["policy"]
    return ref


def verified(vault: Path, home: Path, thread: str, ref: Json) -> tuple[Path, Json, Json]:
    validate_ref(ref, thread)
    root = safe(vault / ref["run"])
    data = safe(root / "plan.json", file=True).read_bytes()
    need(digest(data) == ref["sha256"], "Backup plan checksum mismatch.")
    plan = parse(data)
    body = safe(root / "manifest.json", file=True).read_bytes()
    need(
        digest(body) == plan["manifest"] and plan["format"] == FORMAT and plan["thread"] == thread,
        "Invalid backup manifest.",
    )
    meta = parse(body)
    verify_raw(root, meta, home, thread)
    need(set(plan["post"]) == set(segments(meta["files"])), "Backup segment set mismatch.")
    return root, meta, plan


def batches(vault: Path, home: Path, thread: str) -> Json:
    book = ledger(vault, home)
    stack = book["stacks"].get(thread, [])
    pending = book["pending"]
    for ref in stack:
        verified(vault, home, thread, ref)
    if pending and pending["thread"] == thread:
        verified(vault, home, thread, pending)
    return {
        "verified_batches": [
            {"depth": i, "saved_bytes": ref["saved_bytes"], "policy": ref["policy"]}
            for i, ref in enumerate(reversed(stack), 1)
        ],
        "pending": bool(pending),
        "recover_this_session": bool(pending and pending["thread"] == thread),
    }
