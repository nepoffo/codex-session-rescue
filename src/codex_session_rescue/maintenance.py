"""Prepare on copies, then journal, swap and verify. Recovery is explicit and repeatable."""

from __future__ import annotations

import tempfile
import uuid
from collections import Counter
from contextlib import closing, nullcontext
from dataclasses import dataclass
from pathlib import Path

from . import indexes, rollback, segments, storage, vault
from .discovery import HISTORY, STATE, SUFFIXES, discover
from .discovery import segments as filenames
from .media import Counts, Policy
from .segments import Layout, Paths
from .storage import Json, Refusal, checksum, digest, need, pack, safe, stamp

PRIVACY = "The vault contains whole databases, sidecars and private data from other sessions. Keep it private."
ESTIMATE = "Active estimate replays linked response items and compaction snapshots. Actual context and token usage can differ."


def diagnose(home: Path, thread: str) -> Json:
    initial = discover(home, thread, files_only=True)
    need(home.parent != home, "Use a dedicated data directory.")
    with tempfile.TemporaryDirectory(dir=home.parent, prefix=".rescue-") as folder:
        paths = segments.unpack(home, list(initial), Path(folder))
        layouts = segments.read(paths, thread, strict=False)
        info = segments.analyze(paths, layouts)
        need(initial == discover(home, thread, files_only=True), "Session changed during analysis.")
    return {
        "disk_bytes": sum(st[0] for st in initial.values()),
        **info,
        "notes": [
            ESTIMATE,
            "Rollout-only diagnosis. Run plan to validate write compatibility and SQLite.",
        ],
    }


@dataclass
class Draft:
    meta: Json
    plan: Json
    sources: Paths
    layouts: list[Layout]
    report: Json
    dependencies: str | None
    reverse: bool = False

    def check_dependencies(self, home: Path) -> None:
        if self.dependencies is None:
            need(self.reverse, "Missing dependency check.")
            return
        need(
            indexes.dependency_digest(home, self.layouts) == self.dependencies,
            "External session headers changed. Check fork dependencies and make a fresh plan.",
        )
        # The history DB is in our transaction. State and all its sidecars are read-only.
        for suffix in SUFFIXES:
            name = STATE + suffix
            path = safe(home / name)
            info = self.meta["files"].get(name)
            need(
                (not path.exists() and info is None)
                or (
                    info is not None
                    and path.exists()
                    and stamp(path) == self.meta["initial"][name]
                    and checksum(path) == info["sha256"]
                ),
                "Session state changed. Check fork dependencies before retrying.",
            )


def prepare(
    home: Path,
    thread: str,
    directory: Path,
    tmp: Path,
    book: Json,
    action: str,
    policy: Policy,
    depth: int,
) -> Draft:
    stack = book["stacks"].get(thread, [])
    if action == "recover":
        need(
            book["pending"] and book["pending"]["thread"] == thread,
            "No interrupted operation for this session.",
        )
        return prepare_recovery(home, thread, directory, tmp, book["pending"])
    need(
        not book["pending"], "Unfinished operation. Run recover for the interrupted session first."
    )
    if action == "rollback":
        need(1 <= depth <= len(stack), "Rollback depth is outside the verified stack.")
    meta = vault.snapshot(home, thread, tmp, False)
    raw = tmp / "raw"
    paths = segments.unpack(raw, filenames(meta["files"]), tmp)
    prior = segments.read(paths, thread)
    db, dependencies = indexes.inspect(home, raw, tmp, prior)
    storage.reserve(tmp, 3 * sum(layout.size for layout in prior))
    counts: Counts = Counter()
    restore: indexes.Restore = {}
    originals: rollback.Originals = {}
    if action == "clean":
        if stack:
            _, _, previous = vault.verified(directory, home, thread, stack[-1])
            rollback.check_prefixes(paths, thread, previous)
        dest, layouts, counts = segments.rewrite(paths, prior, tmp, thread, policy)
    else:
        dest, layouts, restore, originals = rollback.undo(
            paths, prior, tmp, directory, home, thread, stack[-depth:]
        )
    with closing(indexes.connect(db)) as conn:
        changes = indexes.patches(
            conn, prior, layouts, policy if action == "clean" else None, restore, counts
        )
    indexes.rehearse(db, changes, layouts)
    sources, post = rollback.targets(raw, paths, dest, tmp, originals)
    plan = {
        "format": vault.FORMAT,
        "thread": thread,
        "action": action,
        "policy": policy.value if action == "clean" else None,
        "depth": depth,
        "post": post,
        "manifest": digest(pack(meta)),
        "changes": changes,
    }
    report = {
        "decoded_before": sum(layout.size for layout in prior),
        "decoded_after": sum(layout.size for layout in layouts),
        "batches_before": len(stack),
        "changes": dict(counts),
    }
    if action == "clean":
        report["active_before"] = segments.analyze(paths, prior)["active_estimate"]
        report["active_after"] = segments.analyze(dest, layouts)["active_estimate"]
    return Draft(meta, plan, sources, layouts, report, dependencies)


def prepare_recovery(home: Path, thread: str, directory: Path, tmp: Path, ref: Json) -> Draft:
    root, old, plan = vault.verified(directory, home, thread, ref)
    meta = vault.snapshot(home, thread, tmp, True)
    names = filenames(old["files"])
    need(filenames(meta["files"]) == names, "The interrupted segment set changed.")
    for n in names:
        need(
            meta["files"][n]["sha256"] in (old["files"][n]["sha256"], plan["post"][n]["hash"]),
            "Independent changes after interruption. Keep all files for manual inspection.",
        )
    sources = {n: root / "raw" / n for n in names}
    layouts = segments.read(segments.unpack(root / "raw", names, tmp), thread)
    # An interruption before the first replacement can leave a pending entry
    # even though SQLite rolled back. Never write to this store just to clear it.
    if all(meta["files"][n] == old["files"][n] for n in names) and not meta["files"].get(
        HISTORY + "-journal", {}
    ).get("size"):
        current = indexes.clone(tmp / "raw", tmp / "current", HISTORY)
        previous = indexes.clone(root / "raw", tmp / "previous", HISTORY)
        if checksum(current) == checksum(previous):
            with closing(
                indexes.connect(indexes.clone(tmp / "raw", tmp / "current", STATE))
            ) as state:
                indexes.validate_state(state, home, layouts)
            with closing(indexes.connect(current)) as conn:
                indexes.apply_rows(conn, plan["changes"], layouts, reverse=True, verify_only=True)
            return Draft(
                meta, plan, sources, layouts, {"interrupted_action": plan["action"]}, None, True
            )
    db, dependencies = indexes.inspect(home, tmp / "raw", tmp, layouts, recover=True)
    indexes.rehearse(db, plan["changes"], layouts, reverse=True)
    return Draft(
        meta, plan, sources, layouts, {"interrupted_action": plan["action"]}, dependencies, True
    )


def summarize(draft: Draft, book: Json, directory: Path) -> Json:
    plan, meta = draft.plan, draft.meta
    disk = sum(meta["files"][n]["size"] for n in draft.sources)
    after = sum(p.stat().st_size for p in draft.sources.values())
    changed = sum(meta["files"][n]["sha256"] != v["hash"] for n, v in plan["post"].items())
    warnings = [
        PRIVACY,
        "Only rollout sizes are shown. Backups consume additional space. Close all clients before writing.",
    ]
    action = "recover" if draft.reverse else plan["action"]
    if draft.layouts[0].inherited_end is not None:
        warnings.append(
            "The selected child includes its own copy of parent history. Only the child copy and its projection are targeted."
        )
    if action == "clean":
        warnings += [
            ESTIMATE,
            "Selected media is removed from stored outputs and snapshots, including unlinked tails. Text logs and preview paths remain.",
        ]
        if plan["policy"] == Policy.USER:
            warnings.append(
                "User attachments and projection references will be removed. External originals are never opened."
            )
    elif action == "rollback":
        warnings.append("Restores the selected batch prefixes, retaining appended records.")
    elif draft.dependencies is None:
        warnings.append("Original segments and index verified. Only the backup vault will change.")
    else:
        warnings.append(
            "Returns to the pre-interruption state. Keep all clients closed until verified."
        )
    report = {
        "action": action,
        **draft.report,
        "disk_before": disk,
        "disk_after": after,
        "saved_bytes": disk - after,
        "backup_raw_bytes": sum(row["size"] for row in meta["files"].values()),
        "projection_patches": 0 if draft.dependencies is None else len(plan["changes"]),
        "warnings": warnings,
    }
    if action == "clean":
        report["policy"] = plan["policy"]
    if action == "rollback":
        report["depth"] = plan["depth"]
    if not draft.reverse and not changed and not plan["changes"]:
        report["status"] = "no changes"
    else:
        report["status"] = "dry run"
        report["confirmation"] = digest(
            pack([str(directory), book, meta, plan, draft.reverse, draft.dependencies])
        )
    return report


def write_live(
    home: Path, directory: Path, draft: Draft, ref: Json, pending: Json, final: Json
) -> None:
    thread = draft.meta["thread"]
    _, sealed, plan = vault.verified(directory, home, thread, ref)
    need(plan == draft.plan, "Rehearsed patch no longer matches the backup.")
    expected = {
        n: sealed["files"][n]["sha256"] if draft.reverse else value["hash"]
        for n, value in plan["post"].items()
    }
    need(expected == {n: checksum(p) for n, p in draft.sources.items()}, "Staged source mismatch.")
    if draft.reverse and draft.dependencies is None:
        storage.offline()
        vault.unchanged(home, draft.meta)
        vault.update(directory, home, pending, final)
        return
    swaps = []
    stages = []
    try:
        for n, path in draft.sources.items():
            if draft.meta["files"][n]["sha256"] == expected[n]:
                continue
            dest = safe(home / n, file=True)
            # An interrupted copy must never block another recovery attempt.
            stage = dest.with_name(".rescue-" + uuid.uuid4().hex + ".tmp")
            need(not safe(stage).exists(), "Unexpected staging file.")
            stages.append(stage)
            storage.copy_file(path, stage)
            need(checksum(stage) == expected[n], "Staged file checksum failed.")
            swaps.append((stage, dest, n))
        vault.unchanged(home, draft.meta)
        need(vault.ledger(directory, home) == pending, "Pending journal changed.")
        storage.offline()
        draft.check_dependencies(home)
        with closing(indexes.connect(home / HISTORY)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            indexes.apply_rows(db, plan["changes"], draft.layouts, reverse=draft.reverse)
            for stage, dest, n in swaps:
                storage.offline()
                need(
                    stamp(dest) == draft.meta["initial"][n]
                    and checksum(dest) == draft.meta["files"][n]["sha256"],
                    "Segment changed immediately before replacement.",
                )
                need(
                    checksum(safe(stage, file=True)) == expected[n],
                    "Stage changed before replacement.",
                )
                draft.check_dependencies(home)
                storage.replace(stage, dest)
            verify_written(home, thread, expected)
            draft.check_dependencies(home)
            storage.offline()
        with closing(indexes.connect(home / HISTORY)) as db:
            indexes.check(db)
            indexes.apply_rows(
                db, plan["changes"], draft.layouts, reverse=draft.reverse, verify_only=True
            )
        verify_written(home, thread, expected)
        storage.offline()
        draft.check_dependencies(home)
        vault.update(directory, home, pending, final)
    finally:
        for stage in stages:
            stage.unlink(missing_ok=True)


def verify_written(home: Path, thread: str, expected: dict[str, str]) -> None:
    names = discover(home, thread, files_only=True)
    need(
        set(names) == set(expected) and all(checksum(home / n) == v for n, v in expected.items()),
        "Rollout read-back failed.",
    )


def publish(home: Path, directory: Path, tmp: Path, book: Json, draft: Draft) -> None:
    thread = draft.meta["thread"]
    plan = draft.plan
    storage.offline()
    vault.unchanged(home, draft.meta)
    draft.check_dependencies(home)
    need(vault.ledger(directory, home) == book, "Vault changed. Make a fresh plan.")
    raw_size = sum(row["size"] for row in draft.meta["files"].values())
    storage.reserve(directory.parent, (1 if draft.reverse else 2) * raw_size)
    storage.reserve(
        home,
        sum(p.stat().st_size for p in draft.sources.values())
        + draft.meta["files"][HISTORY]["size"],
    )
    backup = vault.persist(tmp, directory, home, draft.meta, None if draft.reverse else plan)
    stacks = dict(book["stacks"])
    if draft.reverse:
        pending = book
        ref = book["pending"]
        entry = {"action": "recover", "run": ref["run"], "safety": backup["run"]}
    else:
        ref = backup
        stack = stacks.get(thread, [])
        stacks[thread] = stack + [ref] if plan["action"] == "clean" else stack[: -plan["depth"]]
        entry = {"action": plan["action"], "run": ref["run"]}
        pending = dict(book, pending=ref)
        storage.offline()
        draft.check_dependencies(home)
        vault.update(directory, home, book, pending)
    final = dict(book, stacks=stacks, pending=None, history=book["history"] + [entry])
    try:
        write_live(home, directory, draft, ref, pending, final)
    except (Exception, KeyboardInterrupt) as exc:
        raise Refusal(
            "Write interrupted. Keep clients closed. Check batches, then run recover for this session."
        ) from exc


def run(
    home: Path,
    thread: str,
    directory: Path,
    action: str,
    *,
    policy: Policy = Policy.TOOLS,
    depth: int = 1,
    confirmation: str | None = None,
) -> Json:
    need(
        action in ("clean", "rollback", "recover") and isinstance(policy, Policy),
        "Invalid operation.",
    )
    directory = storage.vault_path(home, directory)
    writing = confirmation is not None
    with storage.exclusive() if writing else nullcontext():
        book = vault.ledger(directory, home)
        with tempfile.TemporaryDirectory(dir=directory.parent, prefix=".rescue-") as folder:
            tmp = Path(folder)
            draft = prepare(home, thread, directory, tmp, book, action, policy, depth)
            vault.unchanged(home, draft.meta)
            draft.check_dependencies(home)
            report = summarize(draft, book, directory)
            if writing:
                need(
                    "confirmation" in report and confirmation == report["confirmation"],
                    "Confirmation mismatch or stale plan. Review a fresh dry run.",
                )
                publish(home, directory, tmp, book, draft)
                report.pop("confirmation")
                report["status"] = "verified"
            return report
